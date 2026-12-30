"""Importação e exportação de baralhos/flashcards em JSON (backup completo), CSV/TXT e Anki (.apkg)."""

from __future__ import annotations

import csv
import html
import io
import json
import math
import os
import re
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .scheduler import (
    CARD_STATES,
    DEFAULT_EASE_FACTOR,
    MIN_EASE_FACTOR,
    STATE_LEARNING,
    STATE_NEW,
    STATE_RELEARNING,
    STATE_REVIEW,
    ScheduleState,
    ensure_utc,
)
from .store import Card, Deck, FlashcardStore, FlashcardStoreError, _to_iso

JSON_FORMAT_ID = "tae-notes-flashcards"
JSON_FORMAT_VERSION = 1

DUPLICATE_SKIP = "skip"
DUPLICATE_UPDATE = "update"
VALID_DUPLICATE_MODES = (DUPLICATE_SKIP, DUPLICATE_UPDATE)

_DELIMITER_CANDIDATES: tuple[str, ...] = ("\t", ";", ",")

_SEPARATOR_MAP: dict[str, str] = {
    "tab": "\t",
    "\\t": "\t",
    "comma": ",",
    ",": ",",
    "semicolon": ";",
    ";": ";",
}

_FRONT_HEADERS = {"front", "frente", "pergunta", "question", "term", "termo"}
_BACK_HEADERS = {"back", "verso", "resposta", "answer", "definition", "definicao", "definição"}
_TAGS_HEADERS = {"tags", "tag", "etiquetas", "etiqueta"}
_DECK_HEADERS = {"deck", "baralho"}


@dataclass(frozen=True)
class ParsedCard:
    """Card extraído de um arquivo JSON/CSV/TXT antes da persistência."""

    front: str
    back: str
    tags: str = ""
    schedule: ScheduleState | None = None


@dataclass(frozen=True)
class ParsedDeck:
    """Conjunto de cards agrupados sob um nome de baralho sugerido."""

    name: str
    cards: tuple[ParsedCard, ...]


@dataclass(frozen=True)
class ImportPreview:
    """Resumo prévio de um arquivo selecionado para importação."""

    path: Path
    format: str  # "json" | "csv" | "txt"
    decks: tuple[ParsedDeck, ...]
    skipped_invalid: int = 0

    @property
    def card_count(self) -> int:
        return sum(len(d.cards) for d in self.decks)

    @property
    def deck_names(self) -> tuple[str, ...]:
        return tuple(d.name for d in self.decks)

    @property
    def is_multi_deck(self) -> bool:
        return len(self.decks) > 1


@dataclass(frozen=True)
class ExportResult:
    """Resultado de uma operação de exportação."""

    path: Path
    format: str  # "json" | "csv"
    deck_count: int
    card_count: int


@dataclass(frozen=True)
class ImportResult:
    """Resultado de uma operação de importação."""

    imported: int = 0
    updated: int = 0
    skipped_duplicates: int = 0
    skipped_invalid: int = 0
    decks_created: tuple[str, ...] = ()
    target_decks: tuple[str, ...] = ()

    @property
    def total_applied(self) -> int:
        return self.imported + self.updated


# ------------------------------------------------------------------ #
# Helpers de serialização e validação                                #
# ------------------------------------------------------------------ #


def _atomic_write_text(path: Path, content: str) -> None:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.tmp"
    try:
        with tmp_path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        os.replace(tmp_path, target)
    except OSError as exc:
        raise FlashcardStoreError(f"Não foi possível gravar o arquivo: {exc}") from exc
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _card_to_json_dict(card: Card) -> dict[str, Any]:
    return {
        "front": card.front,
        "back": card.back,
        "tags": card.tags,
        "due_date": _to_iso(card.due_at),
        "interval": card.interval,
        "ease_factor": card.ease_factor,
        "repetitions": card.repetitions,
        "state": card.state,
        "step": card.step,
        "lapses": card.lapses,
    }


def _parse_number(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    return None


def _parse_nonneg_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float) and math.isfinite(raw) and raw.is_integer() and raw >= 0:
        return int(raw)
    return None


def _parse_due_date(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z") or cleaned.endswith("z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_schedule_metadata(raw: dict[str, Any]) -> ScheduleState | None:
    """Extrai e valida metadados SM-2 de um objeto JSON de card.

    Retorna `None` caso algum dos campos essenciais (`due_date`, `interval`,
    `ease_factor`, `repetitions`) esteja ausente ou inválido, sinalizando que
    o card deve ser inicializado como novo.
    """
    due_raw = raw.get("due_date") if "due_date" in raw else raw.get("due_at")
    due_dt = _parse_due_date(due_raw)
    interval = _parse_number(raw.get("interval"))
    ease_factor = _parse_number(raw.get("ease_factor"))
    repetitions = _parse_nonneg_int(raw.get("repetitions"))

    if (
        due_dt is None
        or interval is None
        or interval < 0.0
        or ease_factor is None
        or ease_factor < MIN_EASE_FACTOR
        or repetitions is None
    ):
        return None

    state_raw = raw.get("state")
    if isinstance(state_raw, str) and state_raw in CARD_STATES:
        state = state_raw
    elif repetitions > 0 or interval >= 1.0:
        state = STATE_REVIEW
    elif interval > 0.0:
        state = STATE_LEARNING
    else:
        state = STATE_NEW

    step = _parse_nonneg_int(raw.get("step"))
    lapses = _parse_nonneg_int(raw.get("lapses"))

    return ScheduleState(
        state=state,
        step=step if step is not None else 0,
        ease_factor=ease_factor,
        interval=interval,
        repetitions=repetitions,
        lapses=lapses if lapses is not None else 0,
        due_at=due_dt,
    )


def _coerce_tags(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, list):
        return ", ".join(str(item).strip() for item in raw if str(item).strip())
    return str(raw).strip()


# ------------------------------------------------------------------ #
# Exportação                                                         #
# ------------------------------------------------------------------ #


def suggest_export_filename(deck_name: str | None = None, fmt: str = "json") -> str:
    """Sugere um nome de arquivo seguro para a exportação."""
    low = fmt.lower()
    ext = low if low in ("csv", "tsv") else "json"
    if not deck_name:
        return f"flashcards-backup.{ext}"
    slug = re.sub(r'[\\/:*?"<>|]+', "_", deck_name.strip()).strip(" .")
    if not slug:
        slug = "baralho"
    return f"{slug}.{ext}"


def export_decks(
    store: FlashcardStore,
    path: Path | str,
    *,
    deck_id: int | None = None,
    fmt: str | None = None,
    now: datetime | None = None,
) -> ExportResult:
    """Exporta um baralho específico ou todos os baralhos para JSON, CSV ou TSV (UTF-8)."""
    from ..flashcard_io import ImportedCard, export_delimited

    target = Path(path).expanduser()
    resolved_fmt = (fmt or target.suffix.lstrip(".")).strip().lower()
    if resolved_fmt not in ("json", "csv", "tsv"):
        raise FlashcardStoreError("Formato de exportação não suportado. Use .json, .csv ou .tsv.")

    decks: list[Deck]
    if deck_id is not None:
        deck = store.get_deck(deck_id, now=now)
        if deck is None:
            raise FlashcardStoreError("Baralho não encontrado.")
        decks = [deck]
    else:
        decks = store.list_decks(now=now)
        if not decks:
            raise FlashcardStoreError("Nenhum baralho disponível para exportar.")

    cards_by_deck: list[tuple[Deck, list[Card]]] = [
        (d, store.list_cards(deck_id=d.id)) for d in decks
    ]
    total_cards = sum(len(cards) for _, cards in cards_by_deck)

    if resolved_fmt == "json":
        exported_at = _to_iso(ensure_utc(now))
        if deck_id is not None:
            only_deck, only_cards = cards_by_deck[0]
            payload: dict[str, Any] = {
                "format": JSON_FORMAT_ID,
                "version": JSON_FORMAT_VERSION,
                "exported_at": exported_at,
                "deck": only_deck.name,
                "cards": [_card_to_json_dict(c) for c in only_cards],
            }
        else:
            payload = {
                "format": JSON_FORMAT_ID,
                "version": JSON_FORMAT_VERSION,
                "exported_at": exported_at,
                "decks": [
                    {
                        "deck": d.name,
                        "cards": [_card_to_json_dict(c) for c in cards],
                    }
                    for d, cards in cards_by_deck
                ],
            }
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(target, content)
    else:
        delim = "\t" if resolved_fmt == "tsv" else ","
        rows = [
            ImportedCard(front=card.front, back=card.back, deck=d.name, tags=card.tags)
            for d, cards in cards_by_deck
            for card in cards
        ]
        export_delimited(rows, target, delimiter=delim, include_deck=False)

    return ExportResult(
        path=target,
        format=resolved_fmt,
        deck_count=len(decks),
        card_count=total_cards,
    )


# ------------------------------------------------------------------ #
# Parsing de JSON e CSV/TXT                                          #
# ------------------------------------------------------------------ #


def _parse_json_cards(
    raw_cards: Any,
    default_deck_name: str,
) -> tuple[list[ParsedDeck], int]:
    if not isinstance(raw_cards, list):
        raise FlashcardStoreError("Estrutura JSON inválida: 'cards' deve ser uma lista.")

    grouped: dict[str, list[ParsedCard]] = {}
    deck_order: list[str] = []
    skipped_invalid = 0

    for item in raw_cards:
        if not isinstance(item, dict):
            skipped_invalid += 1
            continue
        front = str(item.get("front", "") or "").strip()
        back = str(item.get("back", "") or "").strip()
        if not front or not back:
            skipped_invalid += 1
            continue
        tags = _coerce_tags(item.get("tags"))
        schedule = _parse_schedule_metadata(item)
        item_deck = str(item.get("deck", "") or "").strip() or default_deck_name
        if item_deck not in grouped:
            grouped[item_deck] = []
            deck_order.append(item_deck)
        grouped[item_deck].append(ParsedCard(front=front, back=back, tags=tags, schedule=schedule))

    decks = [ParsedDeck(name=name, cards=tuple(grouped[name])) for name in deck_order]
    return decks, skipped_invalid


def _parse_json_content(text: str, path: Path) -> ImportPreview:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FlashcardStoreError(f"Arquivo JSON inválido: {exc.msg}.") from exc

    fallback_name = path.stem.strip() or "Importado"

    if isinstance(data, list):
        decks, skipped = _parse_json_cards(data, fallback_name)
        return ImportPreview(path=path, format="json", decks=tuple(decks), skipped_invalid=skipped)

    if not isinstance(data, dict):
        raise FlashcardStoreError("Estrutura JSON não reconhecida para flashcards.")

    if "decks" in data:
        raw_decks = data["decks"]
        if not isinstance(raw_decks, list):
            raise FlashcardStoreError("Estrutura JSON inválida: 'decks' deve ser uma lista.")
        parsed_decks: list[ParsedDeck] = []
        total_skipped = 0
        for idx, entry in enumerate(raw_decks, start=1):
            if not isinstance(entry, dict):
                total_skipped += 1
                continue
            deck_name = (
                str(entry.get("deck") or entry.get("name") or "").strip()
                or f"{fallback_name} ({idx})"
            )
            sub_decks, skipped = _parse_json_cards(entry.get("cards", []), deck_name)
            total_skipped += skipped
            parsed_decks.extend(sub_decks)
        return ImportPreview(
            path=path,
            format="json",
            decks=tuple(parsed_decks),
            skipped_invalid=total_skipped,
        )

    if "cards" in data:
        deck_name = str(data.get("deck") or data.get("name") or "").strip() or fallback_name
        decks, skipped = _parse_json_cards(data["cards"], deck_name)
        return ImportPreview(path=path, format="json", decks=tuple(decks), skipped_invalid=skipped)

    raise FlashcardStoreError("Arquivo JSON não contém 'cards' nem 'decks'.")


def _extract_anki_directives(lines: list[str]) -> tuple[str | None, str | None, list[str]]:
    """Extrai diretivas iniciais `#separator:` / `#deck:` do Anki e retorna as linhas de dados."""
    sep: str | None = None
    deck_name: str | None = None
    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped:
            idx += 1
            continue
        if stripped.startswith("#"):
            body = stripped[1:].strip()
            if ":" in body:
                key, val = body.split(":", 1)
                key_low = key.strip().lower()
                val_clean = val.strip()
                if key_low == "separator":
                    mapped = _SEPARATOR_MAP.get(val_clean.lower())
                    if mapped is not None:
                        sep = mapped
                elif key_low == "deck" and val_clean:
                    deck_name = val_clean
            idx += 1
            continue
        break
    return sep, deck_name, lines[idx:]


def _detect_delimiter(data_lines: list[str]) -> str:
    """Detecta automaticamente o delimitador entre tabulação, ponto-e-vírgula e vírgula."""
    sample = [line for line in data_lines if line.strip()][:25]
    if not sample:
        return ","

    best_delim = ","
    best_score: tuple[int, int, int] = (-1, -1, -1)
    priority = {"\t": 3, ";": 2, ",": 1}

    for delim in _DELIMITER_CANDIDATES:
        col_counts: list[int] = []
        try:
            reader = csv.reader(sample, delimiter=delim)
            for row in reader:
                if any(cell.strip() for cell in row):
                    col_counts.append(len(row))
        except csv.Error:
            continue
        multi_col = sum(1 for c in col_counts if c >= 2)
        if multi_col == 0:
            continue
        # Penaliza variação no número de colunas entre linhas
        consistent = 1 if len(set(col_counts)) == 1 else 0
        score = (multi_col, consistent, priority[delim])
        if score > best_score:
            best_score = score
            best_delim = delim

    return best_delim


def _parse_delimited_content(text: str, path: Path) -> ImportPreview:
    raw_lines = text.splitlines()
    directive_sep, directive_deck, data_lines = _extract_anki_directives(raw_lines)
    delimiter = directive_sep or _detect_delimiter(data_lines)

    body = "\n".join(data_lines)
    reader = csv.reader(io.StringIO(body), delimiter=delimiter)
    rows = [row for row in reader if any(cell.strip() for cell in row)]

    fmt = "txt" if path.suffix.lower() == ".txt" else "csv"
    default_deck_name = directive_deck or path.stem.strip() or "Importado"

    if not rows:
        return ImportPreview(path=path, format=fmt, decks=(), skipped_invalid=0)

    # Detecta cabeçalho opcional (`front,back,tags`, `frente;verso;tags`, etc.)
    first_norm = [cell.strip().lower() for cell in rows[0]]
    front_idx = 0
    back_idx = 1
    tags_idx: int | None = 2
    deck_idx: int | None = None
    start_row = 0

    if (
        len(first_norm) >= 2
        and first_norm[0] in _FRONT_HEADERS
        and first_norm[1] in _BACK_HEADERS
    ):
        start_row = 1
        tags_idx = None
        for idx, col_name in enumerate(first_norm):
            if col_name in _FRONT_HEADERS:
                front_idx = idx
            elif col_name in _BACK_HEADERS:
                back_idx = idx
            elif col_name in _TAGS_HEADERS:
                tags_idx = idx
            elif col_name in _DECK_HEADERS:
                deck_idx = idx

    grouped: dict[str, list[ParsedCard]] = {}
    deck_order: list[str] = []
    skipped_invalid = 0

    for row in rows[start_row:]:
        if len(row) <= max(front_idx, back_idx):
            skipped_invalid += 1
            continue
        front = row[front_idx].strip()
        back = row[back_idx].strip()
        if not front or not back:
            skipped_invalid += 1
            continue
        tags = row[tags_idx].strip() if (tags_idx is not None and tags_idx < len(row)) else ""
        row_deck = (
            row[deck_idx].strip()
            if (deck_idx is not None and deck_idx < len(row) and row[deck_idx].strip())
            else default_deck_name
        )
        if row_deck not in grouped:
            grouped[row_deck] = []
            deck_order.append(row_deck)
        grouped[row_deck].append(ParsedCard(front=front, back=back, tags=tags, schedule=None))

    decks = tuple(ParsedDeck(name=name, cards=tuple(grouped[name])) for name in deck_order)
    return ImportPreview(path=path, format=fmt, decks=decks, skipped_invalid=skipped_invalid)


_ZIP_MAGIC = b"PK\x03\x04"

_RE_STYLE_SCRIPT = re.compile(r"<(style|script)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_RE_BR_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)
_RE_BLOCK_BOUNDARY = re.compile(
    r"</(?:div|p|li|tr|h[1-6]|blockquote)>\s*<(?:div|p|li|tr|h[1-6]|blockquote)\b[^>]*>",
    re.IGNORECASE,
)
_RE_BLOCK_CLOSE = re.compile(r"</(?:div|p|li|tr|h[1-6]|blockquote)>", re.IGNORECASE)
_RE_BLOCK_OPEN = re.compile(r"<(?:div|p|li|tr|h[1-6]|blockquote)\b[^>]*>", re.IGNORECASE)
_RE_ANY_HTML_TAG = re.compile(r"<[^>]+>")


def _clean_anki_html(raw: str) -> str:
    """Converte HTML básico de campos do Anki em texto legível com quebras de linha limpas."""
    if not raw:
        return ""
    text = _RE_STYLE_SCRIPT.sub("", raw)
    text = _RE_BLOCK_BOUNDARY.sub("\n", text)
    text = _RE_BR_TAG.sub("\n", text)
    text = _RE_BLOCK_CLOSE.sub("\n", text)
    text = _RE_BLOCK_OPEN.sub("\n", text)
    text = _RE_ANY_HTML_TAG.sub("", text)
    text = html.unescape(text).replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _clean_anki_deck_name(raw_name: str, fallback: str) -> str:
    """Normaliza nome de baralho do Anki removendo separadores `::` / `\\x1f` de sub-baralhos."""
    normalized = (raw_name or "").replace("\x1f", "::")
    parts = [part.strip() for part in normalized.split("::") if part.strip()]
    return " / ".join(parts) if parts else fallback


def _decompress_zstd(raw: bytes) -> bytes | None:
    """Tenta descomprimir dados zstd (`collection.anki21b`) usando stdlib (3.14+) ou zstandard."""
    try:
        from compression import zstd as stdlib_zstd  # type: ignore[import-not-found]

        return stdlib_zstd.decompress(raw)
    except Exception:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]

        return zstandard.ZstdDecompressor().decompress(raw)
    except Exception:
        return None


def _extract_apkg_sqlite_bytes(zf: zipfile.ZipFile) -> bytes:
    """Extrai o banco SQLite interno de um pacote `.apkg` priorizando o formato mais recente."""
    names = set(zf.namelist())

    # 1. Anki 2.1 sem compressão (preferido sobre o stub collection.anki2)
    if "collection.anki21" in names:
        return zf.read("collection.anki21")

    # 2. Anki 23.10+ comprimido com zstd (se disponível no ambiente)
    if "collection.anki21b" in names:
        decompressed = _decompress_zstd(zf.read("collection.anki21b"))
        if decompressed is not None:
            return decompressed
        if "collection.anki2" in names:
            return zf.read("collection.anki2")
        raise FlashcardStoreError(
            "Este pacote .apkg usa formato compactado (collection.anki21b) não suportado neste ambiente. "
            "Exporte novamente no Anki marcando a opção de compatibilidade com versões anteriores."
        )

    # 3. Anki 2.0 / 2.1 legado
    if "collection.anki2" in names:
        return zf.read("collection.anki2")

    raise FlashcardStoreError(
        "Pacote .apkg inválido: banco SQLite interno (collection.anki21/collection.anki2) não encontrado."
    )


def _load_anki_decks_map(conn: sqlite3.Connection, fallback: str) -> tuple[datetime | None, dict[int, str]]:
    """Lê `col.crt` e o mapeamento `did -> nome do baralho` do banco SQLite do Anki."""
    crt_dt: datetime | None = None
    deck_names: dict[int, str] = {}

    col_cols = {
        str(row["name"]).lower()
        for row in conn.execute("PRAGMA table_info(col)").fetchall()
    }
    if col_cols:
        select_cols = ["crt"] if "crt" in col_cols else []
        if "decks" in col_cols:
            select_cols.append("decks")
        if select_cols:
            row = conn.execute(f"SELECT {', '.join(select_cols)} FROM col LIMIT 1").fetchone()
            if row is not None:
                if "crt" in col_cols and row["crt"] is not None:
                    try:
                        crt_ts = int(row["crt"])
                        if crt_ts > 0:
                            crt_dt = datetime.fromtimestamp(crt_ts, tz=timezone.utc)
                    except (TypeError, ValueError, OSError):
                        crt_dt = None
                if "decks" in col_cols and row["decks"]:
                    try:
                        decks_json = json.loads(str(row["decks"]))
                        if isinstance(decks_json, dict):
                            for key, info in decks_json.items():
                                if not isinstance(info, dict):
                                    continue
                                try:
                                    did = int(key)
                                except (TypeError, ValueError):
                                    continue
                                raw_name = str(info.get("name", "") or "")
                                deck_names[did] = _clean_anki_deck_name(raw_name, fallback)
                    except json.JSONDecodeError:
                        pass

    # Schema moderno (collection.anki21b): tabela `decks` separada
    if not deck_names:
        has_decks_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'decks'"
        ).fetchone()
        if has_decks_tbl is not None:
            for row in conn.execute("SELECT id, name FROM decks").fetchall():
                try:
                    did = int(row["id"])
                except (TypeError, ValueError):
                    continue
                deck_names[did] = _clean_anki_deck_name(str(row["name"] or ""), fallback)

    return crt_dt, deck_names


def _map_anki_schedule(
    *,
    card_type: int,
    queue: int,
    due: int,
    ivl: int,
    factor: int,
    reps: int,
    lapses: int,
    crt_dt: datetime | None,
) -> ScheduleState:
    """Converte metadados da tabela `cards` do Anki para `ScheduleState` do tae-notes."""
    ease = (
        max(MIN_EASE_FACTOR, round(factor / 1000.0, 4))
        if factor > 0
        else DEFAULT_EASE_FACTOR
    )
    safe_reps = max(0, reps)
    safe_lapses = max(0, lapses)

    # Revisão (type=2 ou queue=2): due representa dias desde col.crt
    if card_type == 2 or queue == 2:
        interval_days = float(ivl) if ivl > 0 else 1.0
        due_dt = (crt_dt + timedelta(days=int(due))) if crt_dt is not None else None
        return ScheduleState(
            state=STATE_REVIEW,
            step=0,
            ease_factor=ease,
            interval=interval_days,
            repetitions=safe_reps,
            lapses=safe_lapses,
            due_at=due_dt,
        )

    # Aprendizagem / reaprendizagem (type=1/3 ou queue=1/3)
    if card_type in (1, 3) or queue in (1, 3):
        state = STATE_RELEARNING if card_type == 3 else STATE_LEARNING
        interval_days = abs(float(ivl)) / 86400.0 if ivl < 0 else float(max(0, ivl))
        return ScheduleState(
            state=state,
            step=0,
            ease_factor=ease,
            interval=interval_days,
            repetitions=safe_reps,
            lapses=safe_lapses,
            due_at=None,
        )

    # Novo (type=0)
    return ScheduleState(
        state=STATE_NEW,
        step=0,
        ease_factor=ease,
        interval=0.0,
        repetitions=0,
        lapses=safe_lapses,
        due_at=None,
    )


def _parse_apkg_file(src: Path) -> ImportPreview:
    """Lê um pacote `.apkg` do Anki (ZIP + SQLite) preservando baralhos e agendamento."""
    try:
        with zipfile.ZipFile(src, "r") as zf:
            db_bytes = _extract_apkg_sqlite_bytes(zf)
    except zipfile.BadZipFile as exc:
        raise FlashcardStoreError("Arquivo .apkg inválido ou corrompido.") from exc
    except OSError as exc:
        raise FlashcardStoreError(f"Não foi possível abrir o pacote .apkg: {exc}") from exc

    fallback_name = src.stem.strip() or "Importado"

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "collection.sqlite"
        db_path.write_bytes(db_bytes)

        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row

            crt_dt, deck_names = _load_anki_decks_map(conn, fallback_name)

            rows = conn.execute(
                """
                SELECT
                    c.did,
                    c.type,
                    c.queue,
                    c.due,
                    c.ivl,
                    c.factor,
                    c.reps,
                    c.lapses,
                    n.flds,
                    n.tags
                FROM cards c
                JOIN notes n ON n.id = c.nid
                ORDER BY c.id ASC
                """
            ).fetchall()
        except sqlite3.Error as exc:
            raise FlashcardStoreError(
                f"Não foi possível ler o banco interno do pacote .apkg: {exc}"
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    grouped: dict[str, list[ParsedCard]] = {}
    deck_order: list[str] = []
    skipped_invalid = 0

    for row in rows:
        raw_flds = str(row["flds"] or "")
        parts = raw_flds.split("\x1f")
        front = _clean_anki_html(parts[0]) if len(parts) >= 1 else ""
        back = _clean_anki_html(parts[1]) if len(parts) >= 2 else ""

        if not back and "{{c" in front:
            back = front
        if not front or not back:
            skipped_invalid += 1
            continue

        raw_tags = str(row["tags"] or "")
        tags = ", ".join(tok.strip() for tok in raw_tags.split() if tok.strip())

        try:
            did = int(row["did"])
        except (TypeError, ValueError):
            did = -1
        deck_name = deck_names.get(did, fallback_name)

        schedule = _map_anki_schedule(
            card_type=int(row["type"] or 0),
            queue=int(row["queue"] or 0),
            due=int(row["due"] or 0),
            ivl=int(row["ivl"] or 0),
            factor=int(row["factor"] or 0),
            reps=int(row["reps"] or 0),
            lapses=int(row["lapses"] or 0),
            crt_dt=crt_dt,
        )

        if deck_name not in grouped:
            grouped[deck_name] = []
            deck_order.append(deck_name)
        grouped[deck_name].append(
            ParsedCard(front=front, back=back, tags=tags, schedule=schedule)
        )

    decks = tuple(ParsedDeck(name=name, cards=tuple(grouped[name])) for name in deck_order)
    return ImportPreview(path=src, format="apkg", decks=decks, skipped_invalid=skipped_invalid)


def _decode_text_bytes(raw: bytes) -> str:
    """Decodifica bytes de texto tentando UTF-8 (com BOM) e fazendo fallback para cp1252/latin-1."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def parse_import_file(path: Path | str) -> ImportPreview:
    """Lê e valida um arquivo `.apkg`, `.json`, `.csv` ou `.txt` para importação de flashcards."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise FlashcardStoreError("Arquivo selecionado não encontrado.")
    try:
        raw_bytes = src.read_bytes()
    except OSError as exc:
        raise FlashcardStoreError(f"Erro ao ler o arquivo: {exc}") from exc

    if not raw_bytes:
        raise FlashcardStoreError("O arquivo selecionado está vazio.")

    suffix = src.suffix.lower()
    if suffix == ".apkg" or raw_bytes.startswith(_ZIP_MAGIC):
        return _parse_apkg_file(src)

    text = _decode_text_bytes(raw_bytes)
    if not text.strip():
        raise FlashcardStoreError("O arquivo selecionado está vazio.")

    if suffix == ".json":
        return _parse_json_content(text, src)
    if suffix in (".csv", ".txt"):
        return _parse_delimited_content(text, src)

    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return _parse_json_content(text, src)
    return _parse_delimited_content(text, src)


# ------------------------------------------------------------------ #
# Importação para o FlashcardStore                                   #
# ------------------------------------------------------------------ #


def import_decks(
    store: FlashcardStore,
    path: Path | str,
    *,
    target_deck_id: int | None = None,
    deck_name: str | None = None,
    on_duplicate: str = DUPLICATE_SKIP,
    now: datetime | None = None,
) -> ImportResult:
    """Importa baralhos/cards de `.json`, `.csv` ou `.txt` para o `FlashcardStore`."""
    if on_duplicate not in VALID_DUPLICATE_MODES:
        raise FlashcardStoreError(f"Modo de duplicatas inválido: {on_duplicate}")

    preview = parse_import_file(path)
    if preview.card_count == 0:
        raise FlashcardStoreError("Nenhum card válido encontrado no arquivo.")

    fixed_deck: Deck | None = None
    if target_deck_id is not None:
        fixed_deck = store.get_deck(target_deck_id, now=now)
        if fixed_deck is None:
            raise FlashcardStoreError("Baralho de destino não encontrado.")

    imported = 0
    updated = 0
    skipped_duplicates = 0
    decks_created: list[str] = []
    target_decks: list[str] = []
    seen_targets: set[str] = set()

    custom_name = deck_name.strip() if deck_name else ""

    for parsed_deck in preview.decks:
        if fixed_deck is not None:
            dest_deck = fixed_deck
        else:
            resolved_name = custom_name or parsed_deck.name.strip() or preview.path.stem or "Importado"
            existing_deck = store.get_deck_by_name(resolved_name, now=now)
            if existing_deck is not None:
                dest_deck = existing_deck
            else:
                dest_deck = store.create_deck(resolved_name, now=now)
                decks_created.append(dest_deck.name)

        if dest_deck.name not in seen_targets:
            seen_targets.add(dest_deck.name)
            target_decks.append(dest_deck.name)

        for item in parsed_deck.cards:
            existing_card = store.find_card_by_front(dest_deck.id, item.front)
            if existing_card is not None:
                if on_duplicate == DUPLICATE_SKIP:
                    skipped_duplicates += 1
                    continue
                store.update_card(
                    existing_card.id,
                    back=item.back,
                    tags=item.tags,
                    schedule=item.schedule,
                    now=now,
                )
                updated += 1
            else:
                store.create_card(
                    dest_deck.id,
                    item.front,
                    item.back,
                    item.tags,
                    schedule=item.schedule,
                    now=now,
                )
                imported += 1

    return ImportResult(
        imported=imported,
        updated=updated,
        skipped_duplicates=skipped_duplicates,
        skipped_invalid=preview.skipped_invalid,
        decks_created=tuple(decks_created),
        target_decks=tuple(target_decks),
    )


# ------------------------------------------------------------------ #
# Mensagens resumidas para avisos/toasts na UI                       #
# ------------------------------------------------------------------ #


def format_export_summary(result: ExportResult, *, deck_name: str | None = None) -> str:
    card_word = "card" if result.card_count == 1 else "cards"
    fmt_label = result.format.upper()
    if deck_name:
        return f'Baralho "{deck_name}" exportado em {fmt_label} ({result.card_count} {card_word}).'
    deck_word = "baralho" if result.deck_count == 1 else "baralhos"
    return (
        f"{result.deck_count} {deck_word} exportados em {fmt_label} "
        f"({result.card_count} {card_word})."
    )


def format_import_summary(result: ImportResult) -> str:
    parts: list[str] = []
    if result.imported > 0:
        word = "card importado" if result.imported == 1 else "cards importados"
        parts.append(f"{result.imported} {word}")
    if result.updated > 0:
        word = "atualizado" if result.updated == 1 else "atualizados"
        parts.append(f"{result.updated} {word}")
    if result.skipped_duplicates > 0:
        word = "duplicata ignorada" if result.skipped_duplicates == 1 else "duplicatas ignoradas"
        parts.append(f"{result.skipped_duplicates} {word}")

    if not parts:
        return "Nenhum card importado."

    summary = ", ".join(parts)
    if len(result.target_decks) == 1:
        return f'{summary} em "{result.target_decks[0]}".'
    return f"{summary}."
