"""Motor puro (sem Qt) de importação/exportação de flashcards (.apkg, .csv, .tsv).

Regras de portabilidade e segurança:
- Zero dependências externas (apenas stdlib Python).
- Apenas `pathlib` (sem `os.path`) e `encoding="utf-8"` explícito.
- Proteção contra zip-slip e zip-bombs na leitura de `.apkg`.
- Fechamento explícito de conexões `sqlite3` em `try/finally` antes de limpar
  diretórios temporários (essencial no Windows).
"""

from __future__ import annotations

import csv
import html
import io
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

MAX_APKG_DB_BYTES = 256 * 1024 * 1024  # 256 MiB por arquivo interno
MAX_APKG_TOTAL_BYTES = 512 * 1024 * 1024  # 512 MiB descompactado total

_ZIP_MAGIC = b"PK\x03\x04"
_SQLITE_MAGIC = b"SQLite format 3\x00"

_FRONT_HEADERS: frozenset[str] = frozenset(
    {"front", "frente", "pergunta", "question", "term", "termo"}
)
_BACK_HEADERS: frozenset[str] = frozenset(
    {"back", "verso", "resposta", "answer", "definition", "definicao", "definição"}
)
_DECK_HEADERS: frozenset[str] = frozenset({"deck", "baralho"})
_TAGS_HEADERS: frozenset[str] = frozenset({"tags", "tag", "etiquetas", "etiqueta"})

_VALID_DELIMITERS: tuple[str, ...] = ("\t", ";", ",")

_RE_STYLE_SCRIPT = re.compile(r"<(style|script)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_RE_SOUND = re.compile(r"\[sound:[^\]]*\]", re.IGNORECASE)
_RE_IMG_ALT = re.compile(
    r"""<img\b[^>]*\balt\s*=\s*(?:"([^"]*)"|'([^']*)')[^>]*>""",
    re.IGNORECASE,
)
_RE_IMG_ANY = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_RE_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_RE_BLOCK_BOUNDARY = re.compile(
    r"</(?:div|p|li|tr|h[1-6]|blockquote)>\s*<(?:div|p|li|tr|h[1-6]|blockquote)\b[^>]*>",
    re.IGNORECASE,
)
_RE_BLOCK_CLOSE = re.compile(r"</(?:div|p|li|tr|h[1-6]|blockquote)>", re.IGNORECASE)
_RE_BLOCK_OPEN = re.compile(r"<(?:div|p|li|tr|h[1-6]|blockquote)\b[^>]*>", re.IGNORECASE)
_RE_LI_OPEN = re.compile(r"<li\b[^>]*>", re.IGNORECASE)
_RE_ANY_TAG = re.compile(r"<[^>]+>")
_RE_CLOZE = re.compile(r"\{\{c(\d+)::(.+?)(?:::([^}]+))?\}\}", re.DOTALL)


class FlashcardIOError(ValueError):
    """Erro base para importação/exportação de flashcards."""


class UnsupportedApkgFormatError(FlashcardIOError):
    """Pacote `.apkg` usa apenas `collection.anki21b` (zstd/protobuf não suportado)."""


@dataclass(frozen=True)
class ImportedCard:
    """Card normalizado pronto para pré-visualização ou gravação no store."""

    front: str
    back: str
    deck: str
    tags: str = ""
    schedule_meta: dict[str, Any] | None = None

    def dedup_key(self) -> tuple[str, str, str]:
        return (
            self.deck.strip().casefold(),
            self.front.strip().casefold(),
            self.back.strip().casefold(),
        )


@dataclass(frozen=True)
class ImportReport:
    """Relatório estruturado retornado pelos importadores `.apkg`, `.csv` e `.tsv`."""

    cards: tuple[ImportedCard, ...]
    imported: int
    skipped_empty: int
    skipped_unsupported: int
    duplicates: int
    decks_summary: dict[str, int]
    format: str  # "apkg" | "csv" | "tsv"
    delimiter: str | None = None


def _normalize_tags(raw_tags: str) -> str:
    """Normaliza tags separadas por vírgula, ponto-e-vírgula ou espaço."""
    if not raw_tags:
        return ""
    if "," in raw_tags or ";" in raw_tags:
        parts = [p.strip() for p in raw_tags.replace(";", ",").split(",")]
    else:
        parts = [p.strip() for p in raw_tags.split()]
    seen: set[str] = set()
    cleaned: list[str] = []
    for part in parts:
        token = part.lstrip("#").strip()
        if not token:
            continue
        low = token.casefold()
        if low not in seen:
            seen.add(low)
            cleaned.append(token)
    return ", ".join(cleaned)


def clean_anki_html(raw: str) -> str:
    """Converte HTML de campos Anki em texto limpo preservando quebras de linha."""
    if not raw:
        return ""
    text = _RE_STYLE_SCRIPT.sub("", raw)
    text = _RE_SOUND.sub("", text)

    def _replace_img_alt(match: re.Match[str]) -> str:
        alt = (match.group(1) or match.group(2) or "").strip()
        return f"[{alt}]" if alt else ""

    text = _RE_IMG_ALT.sub(_replace_img_alt, text)
    text = _RE_IMG_ANY.sub("", text)
    text = _RE_BLOCK_BOUNDARY.sub("\n", text)
    text = _RE_BR.sub("\n", text)
    text = _RE_LI_OPEN.sub("\n- ", text)
    text = _RE_BLOCK_CLOSE.sub("\n", text)
    text = _RE_BLOCK_OPEN.sub("\n", text)
    text = _RE_ANY_TAG.sub("", text)
    text = html.unescape(text).replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def normalize_deck_name(raw_name: str, fallback: str = "Importado") -> str:
    """Normaliza hierarquia `::` ou `\\x1f` de sub-baralhos do Anki em nome legível."""
    normalized = (raw_name or "").replace("\x1f", "::")
    parts = [part.strip() for part in normalized.split("::") if part.strip()]
    return " / ".join(parts) if parts else fallback


def extract_cloze_front_back(text: str, extra_back: str = "") -> tuple[str, str]:
    """Extrai `(front, back)` de uma nota Cloze (`{{c1::resposta::dica}}`).

    - `front`: substitui o trecho oculto por `[...]` (ou `[dica]` quando houver).
    - `back`: revela o texto completo da resposta e anexa campos extras se existirem.
    """
    if not _RE_CLOZE.search(text):
        return text.strip(), extra_back.strip()

    def _to_front(match: re.Match[str]) -> str:
        hint = (match.group(3) or "").strip()
        return f"[{hint}]" if hint else "[...]"

    def _to_back(match: re.Match[str]) -> str:
        return match.group(2).strip()

    front = _RE_CLOZE.sub(_to_front, text).strip()
    revealed = _RE_CLOZE.sub(_to_back, text).strip()
    extra = extra_back.strip()
    if extra and extra != revealed:
        back = f"{revealed}\n\n{extra}"
    else:
        back = revealed
    return front, back


def _validate_zip_members(zf: zipfile.ZipFile) -> None:
    """Valida contra zip-slip (caminhos absolutos ou `..`) e zip-bombs."""
    total_size = 0
    for info in zf.infolist():
        name = info.filename
        normalized = name.replace("\\", "/")
        pure = PurePosixPath(normalized)
        if (
            normalized.startswith("/")
            or pure.is_absolute()
            or ".." in pure.parts
            or re.match(r"^[A-Za-z]:", normalized)
        ):
            raise FlashcardIOError(
                f"Arquivo .apkg rejeitado por caminho inseguro (zip-slip): {name}"
            )
        if info.file_size > MAX_APKG_DB_BYTES:
            raise FlashcardIOError("Arquivo interno do pacote .apkg excede o limite de tamanho.")
        total_size += max(0, info.file_size)
        if total_size > MAX_APKG_TOTAL_BYTES:
            raise FlashcardIOError("Tamanho total descompactado do pacote .apkg excede o limite.")


def _is_valid_sqlite_bytes(raw: bytes) -> bool:
    return len(raw) >= 16 and raw[:16] == _SQLITE_MAGIC


def _is_anki21b_stub_sqlite(db_path: Path) -> bool:
    """Detecta o banco stub `collection.anki2` gerado pelo Anki moderno junto de `anki21b`."""
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path))
        rows = conn.execute("SELECT flds FROM notes LIMIT 3").fetchall()
        if len(rows) == 1:
            text = str(rows[0][0] or "").lower()
            if "please update to the latest anki" in text or "anki21b" in text:
                return True
        return False
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            conn.close()


def _select_apkg_sqlite_bytes(zf: zipfile.ZipFile) -> tuple[bytes, bool]:
    """Seleciona o banco SQLite do `.apkg`, priorizando `collection.anki21` sobre `collection.anki2`.

    Retorna `(db_bytes, has_anki21b)`. Levanta `UnsupportedApkgFormatError` quando
    apenas `collection.anki21b` está disponível.
    """
    names = set(zf.namelist())
    has_anki21b = "collection.anki21b" in names

    if "collection.anki21" in names:
        raw21 = zf.read("collection.anki21")
        if _is_valid_sqlite_bytes(raw21):
            return raw21, has_anki21b

    if "collection.anki2" in names:
        raw2 = zf.read("collection.anki2")
        if _is_valid_sqlite_bytes(raw2):
            return raw2, has_anki21b

    if has_anki21b:
        raise UnsupportedApkgFormatError(
            "Este pacote .apkg usa o formato mais recente do Anki (collection.anki21b / zstd), "
            "ainda não suportado diretamente. Reexporte o baralho no Anki marcando a opção "
            "'Suporte para versões antigas do Anki' (compatibilidade)."
        )

    raise FlashcardIOError(
        "Pacote .apkg inválido: banco SQLite interno (collection.anki21/collection.anki2) não encontrado."
    )


def _load_anki_metadata(
    conn: sqlite3.Connection,
    fallback_deck: str,
) -> tuple[int | None, dict[int, str], dict[int, int]]:
    """Lê `col.crt`, `col.decks` (`did -> nome`) e `col.models` (`mid -> type`, 1=cloze)."""
    crt_ts: int | None = None
    deck_names: dict[int, str] = {}
    model_types: dict[int, int] = {}

    col_cols = {
        str(row["name"]).lower()
        for row in conn.execute("PRAGMA table_info(col)").fetchall()
    }
    select_cols = [c for c in ("crt", "decks", "models") if c in col_cols]
    if select_cols:
        row = conn.execute(f"SELECT {', '.join(select_cols)} FROM col LIMIT 1").fetchone()
        if row is not None:
            if "crt" in col_cols and row["crt"] is not None:
                try:
                    val = int(row["crt"])
                    if val > 0:
                        crt_ts = val
                except (TypeError, ValueError):
                    crt_ts = None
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
                            deck_names[did] = normalize_deck_name(
                                str(info.get("name", "") or ""), fallback_deck
                            )
                except json.JSONDecodeError:
                    pass
            if "models" in col_cols and row["models"]:
                try:
                    models_json = json.loads(str(row["models"]))
                    if isinstance(models_json, dict):
                        for key, info in models_json.items():
                            if not isinstance(info, dict):
                                continue
                            try:
                                mid = int(key)
                                mtype = int(info.get("type", 0) or 0)
                            except (TypeError, ValueError):
                                continue
                            model_types[mid] = mtype
                except json.JSONDecodeError:
                    pass

    return crt_ts, deck_names, model_types


def import_apkg(
    path: Path | str,
    *,
    existing_keys: Iterable[tuple[str, str, str]] = (),
    skip_duplicates: bool = True,
    default_deck: str | None = None,
) -> ImportReport:
    """Importa cards de um arquivo `.apkg` (Anki) em Python puro."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise FlashcardIOError(f"Arquivo não encontrado: {src}")

    try:
        with zipfile.ZipFile(src, "r") as zf:
            _validate_zip_members(zf)
            db_bytes, has_anki21b = _select_apkg_sqlite_bytes(zf)
    except FlashcardIOError:
        raise
    except zipfile.BadZipFile as exc:
        raise FlashcardIOError("Arquivo .apkg inválido ou corrompido.") from exc
    except OSError as exc:
        raise FlashcardIOError(f"Erro ao abrir pacote .apkg: {exc}") from exc

    fallback_deck = (default_deck or "").strip() or src.stem.strip() or "Importado"

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "collection.sqlite"
        db_path.write_bytes(db_bytes)

        if has_anki21b and _is_anki21b_stub_sqlite(db_path):
            raise UnsupportedApkgFormatError(
                "Este pacote .apkg contém apenas collection.anki21b (formato compacto mais recente do Anki). "
                "Reexporte o baralho no Anki marcando 'Suporte para versões antigas do Anki'."
            )

        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            crt_ts, deck_names, model_types = _load_anki_metadata(conn, fallback_deck)
            notes_cols = {
                str(r["name"]).lower()
                for r in conn.execute("PRAGMA table_info(notes)").fetchall()
            }
            cards_cols = {
                str(r["name"]).lower()
                for r in conn.execute("PRAGMA table_info(cards)").fetchall()
            }
            mid_expr = "n.mid" if "mid" in notes_cols else "0 AS mid"
            sched_cols = ("type", "queue", "due", "ivl", "factor", "reps", "lapses")
            has_sched = all(c in cards_cols for c in sched_cols)
            sched_select = (
                ", c.type, c.queue, c.due, c.ivl, c.factor, c.reps, c.lapses"
                if has_sched
                else ""
            )
            rows = conn.execute(
                f"""
                SELECT
                    c.did,
                    {mid_expr},
                    n.flds,
                    n.tags
                    {sched_select}
                FROM cards c
                JOIN notes n ON n.id = c.nid
                ORDER BY c.id ASC
                """
            ).fetchall()
        except sqlite3.Error as exc:
            raise FlashcardIOError(f"Falha ao ler banco SQLite do pacote .apkg: {exc}") from exc
        finally:
            if conn is not None:
                conn.close()

    seen: set[tuple[str, str, str]] = {
        (d.strip().casefold(), f.strip().casefold(), b.strip().casefold())
        for d, f, b in existing_keys
    }
    cards: list[ImportedCard] = []
    decks_summary: dict[str, int] = {}
    skipped_empty = 0
    skipped_unsupported = 0
    duplicates = 0

    for row in rows:
        raw_flds = str(row["flds"] or "")
        parts = raw_flds.split("\x1f")
        cleaned_parts = [clean_anki_html(part) for part in parts]

        try:
            mid = int(row["mid"])
        except (TypeError, ValueError):
            mid = -1
        is_cloze = model_types.get(mid) == 1 or bool(_RE_CLOZE.search(cleaned_parts[0] if cleaned_parts else ""))

        if is_cloze:
            extra = "\n\n".join(p for p in cleaned_parts[1:] if p)
            front, back = extract_cloze_front_back(cleaned_parts[0] if cleaned_parts else "", extra)
        else:
            front = cleaned_parts[0] if len(cleaned_parts) >= 1 else ""
            if len(cleaned_parts) >= 2 and cleaned_parts[1]:
                back = cleaned_parts[1]
            else:
                back = "\n\n".join(p for p in cleaned_parts[2:] if p)

        if not front or not back:
            skipped_empty += 1
            continue

        try:
            did = int(row["did"])
        except (TypeError, ValueError):
            did = -1
        deck_name = deck_names.get(did, fallback_deck)
        tags = _normalize_tags(str(row["tags"] or ""))
        sched_meta: dict[str, Any] | None = None
        if has_sched:
            sched_meta = {
                "crt": crt_ts,
                "type": int(row["type"] or 0),
                "queue": int(row["queue"] or 0),
                "due": int(row["due"] or 0),
                "ivl": int(row["ivl"] or 0),
                "factor": int(row["factor"] or 0),
                "reps": int(row["reps"] or 0),
                "lapses": int(row["lapses"] or 0),
            }

        card = ImportedCard(
            front=front,
            back=back,
            deck=deck_name,
            tags=tags,
            schedule_meta=sched_meta,
        )
        key = card.dedup_key()
        if skip_duplicates and key in seen:
            duplicates += 1
            continue
        seen.add(key)
        cards.append(card)
        decks_summary[deck_name] = decks_summary.get(deck_name, 0) + 1

    return ImportReport(
        cards=tuple(cards),
        imported=len(cards),
        skipped_empty=skipped_empty,
        skipped_unsupported=skipped_unsupported,
        duplicates=duplicates,
        decks_summary=decks_summary,
        format="apkg",
        delimiter=None,
    )


def _decode_delimited_bytes(raw: bytes) -> str:
    """Decodifica bytes de CSV/TSV suportando UTF-8 (com BOM) e fallback controlado."""
    if b"\x00" in raw:
        raise FlashcardIOError("Codificação inválida: arquivo binário ou não suportado.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise FlashcardIOError(
        "Não foi possível decodificar o arquivo de texto. Salve o arquivo em UTF-8 e tente novamente."
    )


def detect_delimiter(text: str, *, suffix: str = "") -> str:
    """Detecta automaticamente o delimitador entre `\\t`, `;` e `,`."""
    sample_lines = [line for line in text.splitlines() if line.strip() and not line.strip().startswith("#")][:30]
    if not sample_lines:
        return "\t" if suffix.lower() == ".tsv" else ","

    sample_text = "\n".join(sample_lines)
    best_delim = "\t" if suffix.lower() == ".tsv" else ","
    best_score: tuple[int, int, int] = (-1, -1, -1)
    priority = {"\t": 3, ";": 2, ",": 1}

    for delim in _VALID_DELIMITERS:
        col_counts: list[int] = []
        try:
            for row in csv.reader(io.StringIO(sample_text), delimiter=delim):
                if any(cell.strip() for cell in row):
                    col_counts.append(len(row))
        except csv.Error:
            continue
        multi_col = sum(1 for c in col_counts if c >= 2)
        if multi_col == 0:
            continue
        consistent = 1 if len(set(col_counts)) == 1 else 0
        score = (multi_col, consistent, priority[delim])
        if score > best_score:
            best_score = score
            best_delim = delim

    return best_delim


def import_delimited(
    path: Path | str,
    *,
    delimiter: str | None = None,
    default_deck: str | None = None,
    existing_keys: Iterable[tuple[str, str, str]] = (),
    skip_duplicates: bool = True,
) -> ImportReport:
    """Importa cards de arquivos `.csv` ou `.tsv` (com suporte a BOM, `;`, `,`, `\\t` e multilinhas)."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise FlashcardIOError(f"Arquivo não encontrado: {src}")

    try:
        raw_bytes = src.read_bytes()
    except OSError as exc:
        raise FlashcardIOError(f"Erro ao ler arquivo: {exc}") from exc

    if not raw_bytes:
        raise FlashcardIOError("O arquivo selecionado está vazio.")

    text = _decode_delimited_bytes(raw_bytes)
    if not text.strip():
        raise FlashcardIOError("O arquivo selecionado está vazio.")

    if delimiter is not None and delimiter not in _VALID_DELIMITERS:
        raise FlashcardIOError(f"Delimitador não suportado: {delimiter!r}")

    # Ignora diretivas iniciais estilo Anki (`#separator:tab`, `#deck:Nome`)
    raw_lines = text.splitlines()
    directive_sep: str | None = None
    directive_deck: str | None = None
    start_line = 0
    while start_line < len(raw_lines):
        stripped = raw_lines[start_line].strip()
        if not stripped:
            start_line += 1
            continue
        if stripped.startswith("#") and ":" in stripped[1:]:
            key, val = stripped[1:].split(":", 1)
            key_low = key.strip().lower()
            val_clean = val.strip()
            if key_low == "separator":
                sep_map = {"tab": "\t", "\\t": "\t", "comma": ",", ",": ",", "semicolon": ";", ";": ";"}
                directive_sep = sep_map.get(val_clean.lower(), directive_sep)
            elif key_low == "deck" and val_clean:
                directive_deck = val_clean
            start_line += 1
            continue
        break

    body_text = "\n".join(raw_lines[start_line:])
    resolved_delim = delimiter or directive_sep or detect_delimiter(body_text, suffix=src.suffix)

    try:
        rows = [
            row
            for row in csv.reader(io.StringIO(body_text), delimiter=resolved_delim)
            if any(cell.strip() for cell in row)
        ]
    except csv.Error as exc:
        raise FlashcardIOError(f"Erro ao interpretar CSV/TSV: {exc}") from exc

    fmt = "tsv" if (src.suffix.lower() == ".tsv" or resolved_delim == "\t") else "csv"
    fallback_deck = (default_deck or "").strip() or directive_deck or src.stem.strip() or "Importado"

    if not rows:
        return ImportReport(
            cards=(),
            imported=0,
            skipped_empty=0,
            skipped_unsupported=0,
            duplicates=0,
            decks_summary={},
            format=fmt,
            delimiter=resolved_delim,
        )

    first_norm = [cell.strip().casefold() for cell in rows[0]]
    front_idx = 0
    back_idx = 1
    deck_idx: int | None = None
    tags_idx: int | None = 2
    start_row = 0

    has_front = any(c in _FRONT_HEADERS for c in first_norm)
    has_back = any(c in _BACK_HEADERS for c in first_norm)
    if len(first_norm) >= 2 and has_front and has_back:
        start_row = 1
        tags_idx = None
        for idx, col in enumerate(first_norm):
            if col in _FRONT_HEADERS:
                front_idx = idx
            elif col in _BACK_HEADERS:
                back_idx = idx
            elif col in _DECK_HEADERS:
                deck_idx = idx
            elif col in _TAGS_HEADERS:
                tags_idx = idx

    seen: set[tuple[str, str, str]] = {
        (d.strip().casefold(), f.strip().casefold(), b.strip().casefold())
        for d, f, b in existing_keys
    }
    cards: list[ImportedCard] = []
    decks_summary: dict[str, int] = {}
    skipped_empty = 0
    duplicates = 0

    for row in rows[start_row:]:
        if len(row) <= max(front_idx, back_idx):
            skipped_empty += 1
            continue
        front = row[front_idx].strip()
        back = row[back_idx].strip()
        if not front or not back:
            skipped_empty += 1
            continue
        raw_deck = (
            row[deck_idx].strip()
            if (deck_idx is not None and deck_idx < len(row) and row[deck_idx].strip())
            else fallback_deck
        )
        raw_tags = (
            row[tags_idx].strip()
            if (tags_idx is not None and tags_idx < len(row))
            else ""
        )
        card = ImportedCard(
            front=front,
            back=back,
            deck=raw_deck,
            tags=_normalize_tags(raw_tags),
        )
        key = card.dedup_key()
        if skip_duplicates and key in seen:
            duplicates += 1
            continue
        seen.add(key)
        cards.append(card)
        decks_summary[raw_deck] = decks_summary.get(raw_deck, 0) + 1

    return ImportReport(
        cards=tuple(cards),
        imported=len(cards),
        skipped_empty=skipped_empty,
        skipped_unsupported=0,
        duplicates=duplicates,
        decks_summary=decks_summary,
        format=fmt,
        delimiter=resolved_delim,
    )


def import_flashcards_file(
    path: Path | str,
    *,
    delimiter: str | None = None,
    default_deck: str | None = None,
    existing_keys: Iterable[tuple[str, str, str]] = (),
    skip_duplicates: bool = True,
) -> ImportReport:
    """Despacha importação para `.apkg`, `.csv` ou `.tsv`."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise FlashcardIOError(f"Arquivo não encontrado: {src}")

    try:
        head = src.read_bytes()[:4]
    except OSError as exc:
        raise FlashcardIOError(f"Erro ao ler arquivo: {exc}") from exc

    if src.suffix.lower() == ".apkg" or head == _ZIP_MAGIC:
        return import_apkg(
            src,
            existing_keys=existing_keys,
            skip_duplicates=skip_duplicates,
            default_deck=default_deck,
        )
    return import_delimited(
        src,
        delimiter=delimiter,
        default_deck=default_deck,
        existing_keys=existing_keys,
        skip_duplicates=skip_duplicates,
    )


def export_delimited(
    cards: Sequence[ImportedCard | dict[str, Any]],
    path: Path | str,
    *,
    delimiter: str | None = None,
    include_deck: bool = False,
) -> int:
    """Exporta cards para `.csv` ou `.tsv` em UTF-8 com escrita atômica."""
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    resolved_delim = delimiter or ("\t" if target.suffix.lower() == ".tsv" else ",")
    if resolved_delim not in _VALID_DELIMITERS:
        raise FlashcardIOError(f"Delimitador não suportado: {resolved_delim!r}")

    tmp_path = target.parent / f".{target.name}.{os.getpid()}.tmp"
    count = 0
    try:
        with tmp_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter=resolved_delim, lineterminator="\n")
            if include_deck:
                writer.writerow(["deck", "front", "back", "tags"])
            else:
                writer.writerow(["front", "back", "tags"])
            for item in cards:
                if isinstance(item, ImportedCard):
                    deck_name = item.deck
                    front = item.front
                    back = item.back
                    tags = item.tags
                else:
                    deck_name = str(item.get("deck", "") or "")
                    front = str(item.get("front", "") or "")
                    back = str(item.get("back", "") or "")
                    tags = str(item.get("tags", "") or "")
                if include_deck:
                    writer.writerow([deck_name, front, back, tags])
                else:
                    writer.writerow([front, back, tags])
                count += 1
        tmp_path.replace(target)
    except OSError as exc:
        raise FlashcardIOError(f"Não foi possível gravar o arquivo de exportação: {exc}") from exc
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return count


def split_selection_to_flashcard(text: str) -> tuple[str, str]:
    """Divide uma seleção Markdown em `(front, back)` de forma intuitiva.

    Regras:
    1. Se houver separador explícito `::`, divide no primeiro `::` em `(front, back)`.
    2. Se for multilinha e a primeira linha não vazia parecer título (`# ...`) ou
       pergunta (terminando em `?`), usa-a como `front` e o restante como `back`.
    3. Se for um trecho único terminando em `?`, preenche `front` e deixa `back` vazio.
    4. Caso contrário, preenche `back` e deixa `front` vazio (para digitar a pergunta).
    """
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return "", ""

    if "::" in cleaned:
        left, right = cleaned.split("::", 1)
        left_clean = re.sub(r"^#+\s*", "", left.strip())
        right_clean = right.strip()
        if left_clean or right_clean:
            return left_clean, right_clean

    lines = cleaned.split("\n")
    non_empty_indices = [idx for idx, ln in enumerate(lines) if ln.strip()]
    if len(non_empty_indices) >= 2:
        first_idx = non_empty_indices[0]
        first_line = lines[first_idx].strip()
        rest = "\n".join(lines[first_idx + 1 :]).strip()
        if first_line.startswith("#") or first_line.endswith("?"):
            front = re.sub(r"^#+\s*", "", first_line).strip()
            return front, rest

    if cleaned.endswith("?"):
        return re.sub(r"^#+\s*", "", cleaned).strip(), ""

    return "", cleaned

