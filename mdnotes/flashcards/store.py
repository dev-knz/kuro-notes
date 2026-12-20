"""Persistência SQLite de baralhos e flashcards em `<workspace>/.tae-notes/flashcards.db`."""

from __future__ import annotations

import hashlib
import os
import random
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from .scheduler import (
    CARD_STATES,
    DEFAULT_EASE_FACTOR,
    MIN_EASE_FACTOR,
    RATING_KEYS,
    STATE_LEARNING,
    STATE_NEW,
    STATE_RELEARNING,
    STATE_REVIEW,
    Rating,
    ScheduleState,
    ensure_utc,
    schedule_card,
    shuffle_study_queue,
)

METADATA_DIR_NAME = ".tae-notes"
DB_FILENAME = "flashcards.db"
MEDIA_DIR_NAME = "media"
SUPPORTED_IMAGE_EXTENSIONS: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp")
CONSOLIDATED_INTERVAL_DAYS = 7.0
_UNSET = object()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS decks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    front_image TEXT NOT NULL DEFAULT '',
    back_image TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    source_page INTEGER DEFAULT NULL,
    tags TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'new',
    step INTEGER NOT NULL DEFAULT 0,
    ease_factor REAL NOT NULL DEFAULT 2.5,
    interval REAL NOT NULL DEFAULT 0.0,
    repetitions INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cards_deck_state_due
    ON cards (deck_id, state, due_at);

CREATE TABLE IF NOT EXISTS review_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    rating TEXT NOT NULL,
    ease_factor REAL NOT NULL,
    reviewed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_review_logs_deck_time
    ON review_logs (deck_id, reviewed_at);

CREATE INDEX IF NOT EXISTS idx_review_logs_card_time
    ON review_logs (card_id, reviewed_at);
"""


class FlashcardStoreError(ValueError):
    """Erro de validação ou operação no armazenamento de flashcards."""


def _to_iso(dt: datetime) -> str:
    return ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _from_iso(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalize_tags(tags: str) -> str:
    parts = [part.strip() for part in tags.replace(";", ",").split(",")]
    cleaned: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        low = part.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(part)
    return ", ".join(cleaned)


def _normalize_image_rel(rel_path: str) -> str:
    """Normaliza o caminho relativo da imagem para formato POSIX (`media/<arquivo>`)."""
    cleaned = (rel_path or "").strip().replace("\\", "/")
    if not cleaned:
        return ""
    pure = PurePosixPath(cleaned)
    if pure.is_absolute() or ".." in pure.parts:
        raise FlashcardStoreError("Caminho de imagem inválido.")
    parts = [part for part in pure.parts if part not in ("", ".")]
    if len(parts) < 2 or parts[0] != MEDIA_DIR_NAME:
        raise FlashcardStoreError("O caminho da imagem deve estar dentro de 'media/'.")
    return PurePosixPath(*parts).as_posix()


def _detect_image_extension(raw: bytes) -> str:
    """Identifica extensão suportada a partir dos magic bytes de uma imagem."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    raise FlashcardStoreError("Formato de imagem não suportado. Use PNG, JPG ou WEBP.")


def _normalize_source_path(rel_path: str | None) -> str:
    """Normaliza o caminho relativo da nota/PDF de origem em formato POSIX seguro."""
    cleaned = (rel_path or "").strip().replace("\\", "/")
    if not cleaned:
        return ""
    pure = PurePosixPath(cleaned)
    if pure.is_absolute() or ".." in pure.parts:
        raise FlashcardStoreError("Caminho de origem do card inválido.")
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts:
        return ""
    return PurePosixPath(*parts).as_posix()


def _normalize_source_page(page: int | None) -> int | None:
    """Normaliza o número da página de origem (1-based) ou retorna None."""
    if page is None:
        return None
    try:
        num = int(page)
    except (TypeError, ValueError) as exc:
        raise FlashcardStoreError("Número da página de origem inválido.") from exc
    return num if num > 0 else None


_MATCH_STOPWORDS: frozenset[str] = frozenset(
    {"a", "as", "o", "os", "e", "da", "das", "de", "do", "dos", "em", "na", "nas", "no", "nos", "para", "por"}
)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _compact_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", _strip_accents(text).casefold())


def _tokenize_match(text: str) -> list[str]:
    clean = _strip_accents(text).casefold()
    # Separa fronteiras letra<->dígito (ex.: "lei8112" -> "lei 8112")
    clean = re.sub(r"([a-z])([0-9])", r"\1 \2", clean)
    clean = re.sub(r"([0-9])([a-z])", r"\1 \2", clean)
    raw_tokens = re.findall(r"[a-z0-9]+", clean)
    tokens = [t for t in raw_tokens if t and t not in _MATCH_STOPWORDS]
    return tokens or raw_tokens


def _score_deck_candidate(deck_name: str, candidate: str, *, weight: float) -> float:
    deck_compact = _compact_key(deck_name)
    cand_compact = _compact_key(candidate)
    if not deck_compact or not cand_compact:
        return 0.0

    # 1. Igualdade exata ignorando espaços, pontuação, caixa e acentos (ex.: lei8112 == Lei 8112)
    if deck_compact == cand_compact:
        return 100.0 * weight

    deck_tokens = set(_tokenize_match(deck_name))
    cand_tokens = set(_tokenize_match(candidate))
    if not deck_tokens or not cand_tokens:
        return 0.0

    # 2. Mesmo conjunto de tokens significativos
    if deck_tokens == cand_tokens:
        return 94.0 * weight

    score = 0.0
    # 3. Substring compacta (ex.: pasta "estatuto" -> "Estatuto da UFMS", ou "Lei 8112" em "Lei nº 8.112-1990")
    shorter = min(len(deck_compact), len(cand_compact))
    longer = max(len(deck_compact), len(cand_compact))
    if shorter >= 3 and (cand_compact in deck_compact or deck_compact in cand_compact):
        ratio = shorter / longer
        score = max(score, (74.0 + 18.0 * ratio) * weight)

    # 4. Sobreposição de tokens significativos (ex.: "sistema_operacional" -> "Sistema Operacional")
    common = deck_tokens & cand_tokens
    if common:
        # Tokens com pelo menos 2 caracteres ou numéricos
        strong_common = {t for t in common if len(t) >= 2 or t.isdigit()}
        if strong_common:
            cov_cand = len(strong_common) / len(cand_tokens)
            cov_deck = len(strong_common) / len(deck_tokens)
            f1 = (2.0 * cov_cand * cov_deck) / (cov_cand + cov_deck)
            best_cov = max(cov_cand, cov_deck)
            token_score = (45.0 * best_cov + 45.0 * f1) * weight
            score = max(score, token_score)

    return score


def suggest_deck_for_source(
    decks: Iterable[Deck],
    source_path: Path | str | None,
    *,
    workspace: Path | None = None,
) -> Deck | None:
    """Seleciona o baralho cujo nome melhor corresponde à pasta ou título do arquivo aberto."""
    deck_list = list(decks)
    if not deck_list or source_path is None:
        return None

    rel_parts: tuple[str, ...]
    if isinstance(source_path, Path):
        if workspace is not None:
            try:
                rel = source_path.resolve().relative_to(workspace.resolve())
                rel_parts = rel.parts
            except (ValueError, OSError):
                rel_parts = (source_path.parent.name, source_path.name) if source_path.parent.name else (source_path.name,)
        else:
            rel_parts = (source_path.parent.name, source_path.name) if source_path.parent.name else (source_path.name,)
    else:
        norm = str(source_path).strip().replace("\\", "/")
        rel_parts = tuple(p for p in PurePosixPath(norm).parts if p not in ("", "."))

    if not rel_parts:
        return None

    # Candidatos ponderados: subpastas (mais próxima primeiro) + nome do arquivo (stem)
    candidates: list[tuple[str, float]] = []
    folders = list(rel_parts[:-1])
    for idx, folder_name in enumerate(reversed(folders)):
        weight = 1.0 if idx == 0 else max(0.85, 1.0 - 0.05 * idx)
        candidates.append((folder_name, weight))
    stem = PurePosixPath(rel_parts[-1]).stem
    if stem:
        candidates.append((stem, 0.92))

    best_deck: Deck | None = None
    best_score = 0.0
    for deck in deck_list:
        deck_best = max(
            (_score_deck_candidate(deck.name, cand, weight=w) for cand, w in candidates),
            default=0.0,
        )
        if deck_best > best_score:
            best_score = deck_best
            best_deck = deck

    return best_deck if best_score >= 38.0 else None


def suggest_new_deck_name(
    source_path: Path | str | None,
    *,
    workspace: Path | None = None,
) -> str:
    """Sugere um nome legível de baralho baseado na pasta (ou título) do arquivo aberto."""
    if source_path is None:
        return ""
    if isinstance(source_path, Path):
        raw = ""
        if workspace is not None:
            try:
                rel = source_path.resolve().relative_to(workspace.resolve())
                if len(rel.parts) > 1:
                    raw = rel.parts[-2]
                else:
                    raw = rel.stem
            except (ValueError, OSError):
                raw = source_path.stem
        else:
            raw = source_path.stem
    else:
        pure = PurePosixPath(str(source_path).strip().replace("\\", "/"))
        parts = [p for p in pure.parts if p not in ("", ".")]
        raw = parts[-2] if len(parts) > 1 else (PurePosixPath(parts[-1]).stem if parts else "")

    cleaned = re.sub(r"[_-]+", " ", raw).strip()
    cleaned = re.sub(r"([a-zA-ZÀ-ÿ])([0-9])", r"\1 \2", cleaned)
    if not cleaned:
        return ""
    if cleaned.islower():
        return cleaned.title()
    return cleaned


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Aplica migrações incrementais seguras em bancos SQLite já existentes."""
    cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(cards)").fetchall()
    }
    if "front_image" not in cols:
        conn.execute("ALTER TABLE cards ADD COLUMN front_image TEXT NOT NULL DEFAULT ''")
    if "back_image" not in cols:
        conn.execute("ALTER TABLE cards ADD COLUMN back_image TEXT NOT NULL DEFAULT ''")
    if "source_path" not in cols:
        conn.execute("ALTER TABLE cards ADD COLUMN source_path TEXT NOT NULL DEFAULT ''")
    if "source_page" not in cols:
        conn.execute("ALTER TABLE cards ADD COLUMN source_page INTEGER DEFAULT NULL")


@dataclass(frozen=True)
class Deck:
    """Baralho de flashcards com contadores de revisão."""

    id: int
    name: str
    created_at: datetime
    new_count: int = 0
    learning_count: int = 0
    review_count: int = 0
    total_count: int = 0

    @property
    def due_total(self) -> int:
        return self.new_count + self.learning_count + self.review_count


@dataclass(frozen=True)
class DeckReviewSummary:
    """Resumo de revisões de flashcards agendadas para um baralho em uma data."""

    deck_id: int
    deck_name: str
    count: int
    overdue_count: int = 0


@dataclass(frozen=True)
class Card:
    """Cartão individual de flashcard persistido no SQLite."""

    id: int
    deck_id: int
    front: str
    back: str
    tags: str
    state: str
    step: int
    ease_factor: float
    interval: float
    repetitions: int
    lapses: int
    due_at: datetime
    created_at: datetime
    updated_at: datetime
    deck_name: str = ""
    front_image: str = ""
    back_image: str = ""
    source_path: str = ""
    source_page: int | None = None

    @property
    def due_date(self) -> datetime:
        """Alias para a data/hora do próximo vencimento."""
        return self.due_at

    @property
    def status_label(self) -> str:
        """Estado legível em português: 'novo', 'aprendendo' ou 'revisao'."""
        if self.state == STATE_NEW:
            return "novo"
        if self.state in (STATE_LEARNING, STATE_RELEARNING):
            return "aprendendo"
        return "revisao"

    def to_schedule_state(self) -> ScheduleState:
        return ScheduleState(
            state=self.state,
            step=self.step,
            ease_factor=self.ease_factor,
            interval=self.interval,
            repetitions=self.repetitions,
            lapses=self.lapses,
            due_at=self.due_at,
        )


@dataclass(frozen=True)
class ReviewLogEntry:
    """Registro histórico de uma resposta dada em uma sessão de estudo."""

    id: int
    card_id: int
    deck_id: int
    rating: str
    ease_factor: float
    reviewed_at: datetime


@dataclass(frozen=True)
class DeckStats:
    """Estatísticas de desempenho SM-2 agregadas por baralho."""

    deck_id: int
    deck_name: str
    total_cards: int
    avg_ease_factor: float
    total_reviews: int
    positive_reviews: int
    accuracy_rate: float | None
    total_lapses: int


@dataclass(frozen=True)
class StudyStatistics:
    """Resumo consolidado de estatísticas de estudo SM-2."""

    total_cards: int = 0
    new_cards: int = 0
    learning_cards: int = 0
    consolidated_cards: int = 0
    total_reviews: int = 0
    positive_reviews: int = 0
    retention_rate: float | None = None
    deck_stats: tuple[DeckStats, ...] = ()
    difficult_cards: tuple[Card, ...] = ()


class FlashcardStore:
    """Gerencia o banco SQLite de baralhos e cartões vinculado ao workspace atual."""

    def __init__(self, workspace: Path | None = None) -> None:
        self._workspace: Path | None = None
        self._db_path: Path | None = None
        self._conn: sqlite3.Connection | None = None
        if workspace is not None:
            self.set_workspace(workspace)

    @property
    def workspace(self) -> Path | None:
        return self._workspace

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    @property
    def media_dir(self) -> Path | None:
        if self._workspace is None:
            return None
        return self._workspace / METADATA_DIR_NAME / MEDIA_DIR_NAME

    def close(self) -> None:
        """Fecha a conexão SQLite atual de forma segura (evita lock de arquivo no Windows)."""
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def set_workspace(self, workspace: Path | None) -> None:
        """Troca o workspace ativo fechando o banco anterior e abrindo `<workspace>/.tae-notes/flashcards.db`."""
        self.close()
        if workspace is None:
            self._workspace = None
            self._db_path = None
            return

        resolved = Path(workspace).expanduser().resolve()
        meta_dir = resolved / METADATA_DIR_NAME
        meta_dir.mkdir(parents=True, exist_ok=True)
        db_file = meta_dir / DB_FILENAME

        conn = sqlite3.connect(str(db_file))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(_SCHEMA_SQL)
        _migrate_schema(conn)
        conn.commit()

        self._workspace = resolved
        self._db_path = db_file
        self._conn = conn

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise FlashcardStoreError("Nenhum workspace aberto para armazenar flashcards.")
        return self._conn

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> Card:
        keys = row.keys()
        raw_page = row["source_page"] if "source_page" in keys else None
        return Card(
            id=int(row["id"]),
            deck_id=int(row["deck_id"]),
            front=str(row["front"]),
            back=str(row["back"]),
            tags=str(row["tags"] or ""),
            state=str(row["state"]),
            step=int(row["step"]),
            ease_factor=float(row["ease_factor"]),
            interval=float(row["interval"]),
            repetitions=int(row["repetitions"]),
            lapses=int(row["lapses"]),
            due_at=_from_iso(str(row["due_at"])),
            created_at=_from_iso(str(row["created_at"])),
            updated_at=_from_iso(str(row["updated_at"])),
            deck_name=str(row["deck_name"]) if "deck_name" in keys and row["deck_name"] is not None else "",
            front_image=str(row["front_image"] or "") if "front_image" in keys else "",
            back_image=str(row["back_image"] or "") if "back_image" in keys else "",
            source_path=str(row["source_path"] or "") if "source_path" in keys else "",
            source_page=int(raw_page) if raw_page is not None and int(raw_page) > 0 else None,
        )

    def resolve_source_path(self, rel_path: str) -> Path | None:
        """Resolve o `source_path` relativo de um card para um `Path` seguro dentro do workspace."""
        if self._workspace is None or not rel_path:
            return None
        try:
            norm = _normalize_source_path(rel_path)
        except FlashcardStoreError:
            return None
        if not norm:
            return None
        root = self._workspace.resolve()
        candidate = (root / norm).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return None
        return candidate

    def relocate_source_paths(self, old_rel: str, new_rel: str, *, is_dir: bool = False) -> int:
        """Atualiza referências `source_path` após renomear ou mover nota/pasta no workspace."""
        if self._conn is None:
            return 0
        try:
            old_norm = _normalize_source_path(old_rel)
            new_norm = _normalize_source_path(new_rel)
        except FlashcardStoreError:
            return 0
        if not old_norm or not new_norm or old_norm == new_norm:
            return 0
        conn = self._conn
        updated = 0
        if not is_dir:
            cur = conn.execute(
                "UPDATE cards SET source_path = ? WHERE source_path = ?",
                (new_norm, old_norm),
            )
            updated = int(cur.rowcount)
        else:
            prefix = f"{old_norm}/"
            rows = conn.execute(
                "SELECT id, source_path FROM cards WHERE source_path = ? OR source_path LIKE ?",
                (old_norm, f"{prefix}%"),
            ).fetchall()
            for row in rows:
                src = str(row["source_path"])
                dst = new_norm if src == old_norm else f"{new_norm}/{src[len(prefix):]}"
                conn.execute("UPDATE cards SET source_path = ? WHERE id = ?", (dst, int(row["id"])))
                updated += 1
        if updated:
            conn.commit()
        return updated

    # ------------------------------------------------------------------ #
    # Armazenamento e limpeza de mídia (`.tae-notes/media/`)             #
    # ------------------------------------------------------------------ #

    def resolve_media_path(self, rel_path: str) -> Path | None:
        """Resolve um caminho relativo POSIX (`media/<arquivo>`) para o `Path` absoluto no workspace."""
        if self._workspace is None or not rel_path:
            return None
        try:
            norm = _normalize_image_rel(rel_path)
        except FlashcardStoreError:
            return None
        if not norm:
            return None
        meta_dir = (self._workspace / METADATA_DIR_NAME).resolve()
        media_root = (meta_dir / MEDIA_DIR_NAME).resolve()
        target = (meta_dir / Path(*PurePosixPath(norm).parts)).resolve()
        try:
            target.relative_to(media_root)
        except ValueError:
            return None
        return target

    def save_media_image(self, source_path_or_qimage: Path | str | bytes | bytearray | object) -> str:
        """Salva imagem (arquivo `.png`/`.jpg`/`.webp`, `QImage`/`QPixmap` ou bytes) em `.tae-notes/media/`.

        Usa nome baseado em hash SHA-256 (`<sha256[:16]>.<ext>`) para deduplicação
        e retorna o caminho relativo em formato POSIX (`media/<arquivo>`).
        """
        self._require_conn()
        media_dir = self.media_dir
        assert media_dir is not None
        media_dir.mkdir(parents=True, exist_ok=True)

        raw: bytes
        norm_ext: str

        if isinstance(source_path_or_qimage, (Path, str)):
            src = Path(source_path_or_qimage).expanduser()
            if not src.is_file():
                raise FlashcardStoreError("Arquivo de imagem não encontrado.")
            ext = src.suffix.lower()
            if ext not in SUPPORTED_IMAGE_EXTENSIONS:
                raise FlashcardStoreError(
                    "Formato de imagem não suportado. Use PNG, JPG ou WEBP."
                )
            norm_ext = ".jpg" if ext == ".jpeg" else ext
            raw = src.read_bytes()
            if not raw:
                raise FlashcardStoreError("Arquivo de imagem vazio.")
        elif isinstance(source_path_or_qimage, (bytes, bytearray)):
            raw = bytes(source_path_or_qimage)
            if not raw:
                raise FlashcardStoreError("A imagem está vazia ou inválida.")
            norm_ext = _detect_image_extension(raw)
        elif hasattr(source_path_or_qimage, "isNull") and hasattr(source_path_or_qimage, "save"):
            img = (
                source_path_or_qimage.toImage()
                if hasattr(source_path_or_qimage, "toImage")
                else source_path_or_qimage
            )
            if img.isNull():
                raise FlashcardStoreError("A imagem está vazia ou inválida.")
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice

            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            ok = img.save(buf, "PNG")
            buf.close()
            if not ok or ba.isEmpty():
                raise FlashcardStoreError("Não foi possível salvar a imagem em PNG.")
            raw = bytes(ba.data())
            norm_ext = ".png"
        else:
            raise FlashcardStoreError("Origem de imagem não suportada.")

        digest = hashlib.sha256(raw).hexdigest()[:16]
        filename = f"{digest}{norm_ext}"
        dest = media_dir / filename
        if not dest.exists():
            tmp_dest = media_dir / f".{filename}.{os.getpid()}.tmp"
            try:
                tmp_dest.write_bytes(raw)
                os.replace(tmp_dest, dest)
            finally:
                if tmp_dest.exists():
                    tmp_dest.unlink(missing_ok=True)
        return PurePosixPath(MEDIA_DIR_NAME, filename).as_posix()

    def _delete_if_unreferenced(self, rel_paths: Iterable[str]) -> int:
        """Remove arquivos de mídia que não são mais referenciados por nenhum card."""
        if self._conn is None or self._workspace is None:
            return 0
        removed = 0
        candidates = {p for p in rel_paths if p}
        for rel in candidates:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM cards WHERE front_image = ? OR back_image = ?",
                (rel, rel),
            ).fetchone()
            if row is not None and int(row["cnt"]) > 0:
                continue
            target = self.resolve_media_path(rel)
            if target is not None and target.is_file():
                try:
                    target.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def cleanup_unused_media(self) -> int:
        """Remove todos os arquivos em `.tae-notes/media/` que não pertencem a nenhum card."""
        if self._conn is None or self.media_dir is None:
            return 0
        media_dir = self.media_dir
        if not media_dir.is_dir():
            return 0
        rows = self._conn.execute(
            "SELECT front_image, back_image FROM cards WHERE front_image != '' OR back_image != ''"
        ).fetchall()
        referenced: set[str] = set()
        for row in rows:
            for col in ("front_image", "back_image"):
                val = str(row[col] or "").strip()
                if val:
                    referenced.add(val)

        removed = 0
        for entry in media_dir.iterdir():
            if not entry.is_file():
                continue
            rel = PurePosixPath(MEDIA_DIR_NAME, entry.name).as_posix()
            if rel not in referenced:
                try:
                    entry.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    # ------------------------------------------------------------------ #
    # CRUD de Baralhos                                                   #
    # ------------------------------------------------------------------ #

    def create_deck(self, name: str, *, now: datetime | None = None) -> Deck:
        conn = self._require_conn()
        cleaned = name.strip()
        if not cleaned:
            raise FlashcardStoreError("O nome do baralho não pode ficar vazio.")
        stamp = _to_iso(ensure_utc(now))
        try:
            cur = conn.execute(
                "INSERT INTO decks (name, created_at) VALUES (?, ?)",
                (cleaned, stamp),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise FlashcardStoreError(f'Já existe um baralho chamado "{cleaned}".') from exc
        deck = self.get_deck(int(cur.lastrowid), now=now)
        assert deck is not None
        return deck

    def rename_deck(self, deck_id: int, new_name: str, *, now: datetime | None = None) -> Deck:
        conn = self._require_conn()
        cleaned = new_name.strip()
        if not cleaned:
            raise FlashcardStoreError("O nome do baralho não pode ficar vazio.")
        try:
            cur = conn.execute(
                "UPDATE decks SET name = ? WHERE id = ?",
                (cleaned, int(deck_id)),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise FlashcardStoreError(f'Já existe um baralho chamado "{cleaned}".') from exc
        if cur.rowcount == 0:
            raise FlashcardStoreError("Baralho não encontrado.")
        deck = self.get_deck(int(deck_id), now=now)
        assert deck is not None
        return deck

    def delete_deck(self, deck_id: int) -> None:
        conn = self._require_conn()
        img_rows = conn.execute(
            "SELECT front_image, back_image FROM cards WHERE deck_id = ?",
            (int(deck_id),),
        ).fetchall()
        old_images = [
            str(row[col])
            for row in img_rows
            for col in ("front_image", "back_image")
            if row[col]
        ]
        conn.execute("DELETE FROM decks WHERE id = ?", (int(deck_id),))
        conn.commit()
        if old_images:
            self._delete_if_unreferenced(old_images)

    def list_decks(
        self,
        *,
        now: datetime | None = None,
        learn_ahead_minutes: int = 20,
    ) -> list[Deck]:
        if self._conn is None:
            return []
        ref = ensure_utc(now)
        now_iso = _to_iso(ref)
        learn_cutoff = _to_iso(ref + timedelta(minutes=max(0, int(learn_ahead_minutes))))
        rows = self._conn.execute(
            """
            SELECT
                d.id,
                d.name,
                d.created_at,
                COALESCE(SUM(CASE WHEN c.state = ? THEN 1 ELSE 0 END), 0) AS new_count,
                COALESCE(SUM(CASE WHEN c.state IN (?, ?) AND c.due_at <= ? THEN 1 ELSE 0 END), 0) AS learning_count,
                COALESCE(SUM(CASE WHEN c.state = ? AND c.due_at <= ? THEN 1 ELSE 0 END), 0) AS review_count,
                COUNT(c.id) AS total_count
            FROM decks d
            LEFT JOIN cards c ON c.deck_id = d.id
            GROUP BY d.id
            ORDER BY d.name COLLATE NOCASE ASC, d.id ASC
            """,
            (STATE_NEW, STATE_LEARNING, STATE_RELEARNING, learn_cutoff, STATE_REVIEW, now_iso),
        ).fetchall()
        return [
            Deck(
                id=int(r["id"]),
                name=str(r["name"]),
                created_at=_from_iso(str(r["created_at"])),
                new_count=int(r["new_count"]),
                learning_count=int(r["learning_count"]),
                review_count=int(r["review_count"]),
                total_count=int(r["total_count"]),
            )
            for r in rows
        ]

    def get_deck(
        self,
        deck_id: int,
        *,
        now: datetime | None = None,
        learn_ahead_minutes: int = 20,
    ) -> Deck | None:
        if self._conn is None:
            return None
        ref = ensure_utc(now)
        now_iso = _to_iso(ref)
        learn_cutoff = _to_iso(ref + timedelta(minutes=max(0, int(learn_ahead_minutes))))
        r = self._conn.execute(
            """
            SELECT
                d.id,
                d.name,
                d.created_at,
                COALESCE(SUM(CASE WHEN c.state = ? THEN 1 ELSE 0 END), 0) AS new_count,
                COALESCE(SUM(CASE WHEN c.state IN (?, ?) AND c.due_at <= ? THEN 1 ELSE 0 END), 0) AS learning_count,
                COALESCE(SUM(CASE WHEN c.state = ? AND c.due_at <= ? THEN 1 ELSE 0 END), 0) AS review_count,
                COUNT(c.id) AS total_count
            FROM decks d
            LEFT JOIN cards c ON c.deck_id = d.id
            WHERE d.id = ?
            GROUP BY d.id
            """,
            (
                STATE_NEW,
                STATE_LEARNING,
                STATE_RELEARNING,
                learn_cutoff,
                STATE_REVIEW,
                now_iso,
                int(deck_id),
            ),
        ).fetchone()
        if r is None:
            return None
        return Deck(
            id=int(r["id"]),
            name=str(r["name"]),
            created_at=_from_iso(str(r["created_at"])),
            new_count=int(r["new_count"]),
            learning_count=int(r["learning_count"]),
            review_count=int(r["review_count"]),
            total_count=int(r["total_count"]),
        )

    def get_deck_by_name(
        self,
        name: str,
        *,
        now: datetime | None = None,
        learn_ahead_minutes: int = 20,
    ) -> Deck | None:
        """Busca um baralho pelo nome exato (após strip)."""
        if self._conn is None:
            return None
        cleaned = name.strip()
        if not cleaned:
            return None
        row = self._conn.execute(
            "SELECT id FROM decks WHERE name = ?",
            (cleaned,),
        ).fetchone()
        if row is None:
            return None
        return self.get_deck(
            int(row["id"]),
            now=now,
            learn_ahead_minutes=learn_ahead_minutes,
        )

    def find_card_by_front(self, deck_id: int, front: str) -> Card | None:
        """Retorna o primeiro cartão no baralho com a frente exatamente igual (após strip)."""
        if self._conn is None:
            return None
        cleaned = front.strip()
        if not cleaned:
            return None
        row = self._conn.execute(
            """
            SELECT c.*, d.name AS deck_name
            FROM cards c
            JOIN decks d ON d.id = c.deck_id
            WHERE c.deck_id = ? AND c.front = ?
            ORDER BY c.id ASC
            LIMIT 1
            """,
            (int(deck_id), cleaned),
        ).fetchone()
        return self._row_to_card(row) if row is not None else None

    # ------------------------------------------------------------------ #
    # CRUD de Cartões e Fila de Revisão                                  #
    # ------------------------------------------------------------------ #

    def create_card(
        self,
        deck_id: int,
        front: str,
        back: str,
        tags: str = "",
        *,
        front_image: str = "",
        back_image: str = "",
        source_path: str = "",
        source_page: int | None = None,
        schedule: ScheduleState | None = None,
        now: datetime | None = None,
    ) -> Card:
        conn = self._require_conn()
        f = front.strip()
        b = back.strip()
        f_img = _normalize_image_rel(front_image)
        b_img = _normalize_image_rel(back_image)
        if not f and not f_img:
            raise FlashcardStoreError("A frente do card não pode ficar vazia.")
        if not b and not b_img:
            raise FlashcardStoreError("O verso do card não pode ficar vazio.")
        ref = ensure_utc(now)
        stamp = _to_iso(ref)
        norm_tags = _normalize_tags(tags)
        norm_source_path = _normalize_source_path(source_path)
        norm_source_page = _normalize_source_page(source_page) if norm_source_path else None

        if schedule is None:
            state = STATE_NEW
            step = 0
            ease_factor = DEFAULT_EASE_FACTOR
            interval = 0.0
            repetitions = 0
            lapses = 0
            due_iso = stamp
        else:
            state = schedule.state if schedule.state in CARD_STATES else STATE_NEW
            step = max(0, int(schedule.step))
            ease_factor = max(MIN_EASE_FACTOR, float(schedule.ease_factor))
            interval = max(0.0, float(schedule.interval))
            repetitions = max(0, int(schedule.repetitions))
            lapses = max(0, int(schedule.lapses))
            due_iso = _to_iso(ensure_utc(schedule.due_at if schedule.due_at is not None else ref))

        try:
            cur = conn.execute(
                """
                INSERT INTO cards (
                    deck_id, front, back, front_image, back_image, tags,
                    source_path, source_page, state, step,
                    ease_factor, interval, repetitions, lapses,
                    due_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(deck_id),
                    f,
                    b,
                    f_img,
                    b_img,
                    norm_tags,
                    norm_source_path,
                    norm_source_page,
                    state,
                    step,
                    ease_factor,
                    interval,
                    repetitions,
                    lapses,
                    due_iso,
                    stamp,
                    stamp,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise FlashcardStoreError("Baralho informado não existe.") from exc
        card = self.get_card(int(cur.lastrowid))
        assert card is not None
        return card

    def update_card(
        self,
        card_id: int,
        deck_id: int | None = None,
        front: str | None = None,
        back: str | None = None,
        tags: str | None = None,
        *,
        front_image: str | None = None,
        back_image: str | None = None,
        source_path: str | None = None,
        source_page: int | None | object = _UNSET,
        schedule: ScheduleState | None = None,
        now: datetime | None = None,
    ) -> Card:
        conn = self._require_conn()
        existing = self.get_card(card_id)
        if existing is None:
            raise FlashcardStoreError("Card não encontrado.")

        new_front = existing.front if front is None else front.strip()
        new_back = existing.back if back is None else back.strip()
        new_front_image = (
            existing.front_image if front_image is None else _normalize_image_rel(front_image)
        )
        new_back_image = (
            existing.back_image if back_image is None else _normalize_image_rel(back_image)
        )
        if not new_front and not new_front_image:
            raise FlashcardStoreError("A frente do card não pode ficar vazia.")
        if not new_back and not new_back_image:
            raise FlashcardStoreError("O verso do card não pode ficar vazio.")
        new_tags = existing.tags if tags is None else _normalize_tags(tags)
        new_deck_id = existing.deck_id if deck_id is None else int(deck_id)
        new_source_path = (
            existing.source_path if source_path is None else _normalize_source_path(source_path)
        )
        if not new_source_path:
            new_source_page = None
        elif source_page is _UNSET:
            new_source_page = existing.source_page
        else:
            new_source_page = _normalize_source_page(source_page)
        ref = ensure_utc(now)
        stamp = _to_iso(ref)

        replaced_images: list[str] = []
        if existing.front_image and existing.front_image != new_front_image:
            replaced_images.append(existing.front_image)
        if existing.back_image and existing.back_image != new_back_image:
            replaced_images.append(existing.back_image)

        try:
            if schedule is None:
                conn.execute(
                    """
                    UPDATE cards
                    SET deck_id = ?, front = ?, back = ?, front_image = ?, back_image = ?,
                        tags = ?, source_path = ?, source_page = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_deck_id,
                        new_front,
                        new_back,
                        new_front_image,
                        new_back_image,
                        new_tags,
                        new_source_path,
                        new_source_page,
                        stamp,
                        int(card_id),
                    ),
                )
            else:
                state = schedule.state if schedule.state in CARD_STATES else STATE_NEW
                step = max(0, int(schedule.step))
                ease_factor = max(MIN_EASE_FACTOR, float(schedule.ease_factor))
                interval = max(0.0, float(schedule.interval))
                repetitions = max(0, int(schedule.repetitions))
                lapses = max(0, int(schedule.lapses))
                due_iso = _to_iso(
                    ensure_utc(schedule.due_at if schedule.due_at is not None else ref)
                )
                conn.execute(
                    """
                    UPDATE cards
                    SET deck_id = ?, front = ?, back = ?, front_image = ?, back_image = ?,
                        tags = ?, source_path = ?, source_page = ?, state = ?, step = ?,
                        ease_factor = ?, interval = ?, repetitions = ?, lapses = ?,
                        due_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_deck_id,
                        new_front,
                        new_back,
                        new_front_image,
                        new_back_image,
                        new_tags,
                        new_source_path,
                        new_source_page,
                        state,
                        step,
                        ease_factor,
                        interval,
                        repetitions,
                        lapses,
                        due_iso,
                        stamp,
                        int(card_id),
                    ),
                )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise FlashcardStoreError("Baralho de destino não existe.") from exc

        if replaced_images:
            self._delete_if_unreferenced(replaced_images)

        updated = self.get_card(card_id)
        assert updated is not None
        return updated

    def reset_card_progress(self, card_id: int, *, now: datetime | None = None) -> Card:
        """Reseta o progresso SM-2 do card (estado novo, ease 2.5, intervalo 0)."""
        conn = self._require_conn()
        existing = self.get_card(card_id)
        if existing is None:
            raise FlashcardStoreError("Card não encontrado.")
        stamp = _to_iso(ensure_utc(now))
        conn.execute(
            """
            UPDATE cards
            SET state = ?, step = 0, ease_factor = ?, interval = 0.0,
                repetitions = 0, lapses = 0, due_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (STATE_NEW, DEFAULT_EASE_FACTOR, stamp, stamp, int(card_id)),
        )
        conn.commit()
        updated = self.get_card(card_id)
        assert updated is not None
        return updated

    def delete_card(self, card_id: int) -> None:
        conn = self._require_conn()
        existing = self.get_card(card_id)
        conn.execute("DELETE FROM cards WHERE id = ?", (int(card_id),))
        conn.commit()
        if existing is not None:
            old_images = [img for img in (existing.front_image, existing.back_image) if img]
            if old_images:
                self._delete_if_unreferenced(old_images)

    def get_card(self, card_id: int) -> Card | None:
        if self._conn is None:
            return None
        row = self._conn.execute(
            """
            SELECT c.*, d.name AS deck_name
            FROM cards c
            JOIN decks d ON d.id = c.deck_id
            WHERE c.id = ?
            """,
            (int(card_id),),
        ).fetchone()
        return self._row_to_card(row) if row is not None else None

    def list_cards(
        self,
        deck_id: int | None = None,
        search_query: str = "",
    ) -> list[Card]:
        """Lista cartões (com `deck_name`, estado e vencimento), filtrando por baralho e texto."""
        if self._conn is None:
            return []
        if deck_id is None:
            rows = self._conn.execute(
                """
                SELECT c.*, d.name AS deck_name
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                ORDER BY c.id ASC
                """
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT c.*, d.name AS deck_name
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                WHERE c.deck_id = ?
                ORDER BY c.id ASC
                """,
                (int(deck_id),),
            ).fetchall()
        cards = [self._row_to_card(r) for r in rows]
        needle = search_query.strip().casefold()
        if not needle:
            return cards
        return [
            card
            for card in cards
            if (
                needle in card.front.casefold()
                or needle in card.back.casefold()
                or needle in card.tags.casefold()
            )
        ]

    def get_due_cards(
        self,
        deck_id: int | None = None,
        *,
        now: datetime | None = None,
        learn_ahead_minutes: int = 0,
    ) -> list[Card]:
        """Retorna os cartões pendentes de estudo ordenados por prioridade (aprendendo -> revisão -> novos).

        Se `deck_id` for `None`, coleta os cartões pendentes de todos os baralhos.
        """
        if self._conn is None:
            return []
        ref = ensure_utc(now)
        now_iso = _to_iso(ref)
        learn_cutoff = _to_iso(ref + timedelta(minutes=max(0, int(learn_ahead_minutes))))
        due_clause = """
            (
                (c.state IN (?, ?) AND c.due_at <= ?)
             OR (c.state = ? AND c.due_at <= ?)
             OR c.state = ?
            )
        """
        order_clause = """
            ORDER BY
                CASE
                    WHEN c.state IN (?, ?) THEN 0
                    WHEN c.state = ? THEN 1
                    ELSE 2
                END ASC,
                c.due_at ASC,
                c.id ASC
        """
        base_params: tuple[object, ...] = (
            STATE_LEARNING,
            STATE_RELEARNING,
            learn_cutoff,
            STATE_REVIEW,
            now_iso,
            STATE_NEW,
            STATE_LEARNING,
            STATE_RELEARNING,
            STATE_REVIEW,
        )
        if deck_id is None:
            rows = self._conn.execute(
                f"""
                SELECT c.*, d.name AS deck_name
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                WHERE {due_clause}
                {order_clause}
                """,
                base_params,
            ).fetchall()
        else:
            rows = self._conn.execute(
                f"""
                SELECT c.*, d.name AS deck_name
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                WHERE c.deck_id = ?
                  AND {due_clause}
                {order_clause}
                """,
                (int(deck_id), *base_params),
            ).fetchall()
        return [self._row_to_card(r) for r in rows]

    def get_all_due_cards(
        self,
        *,
        now: datetime | None = None,
        learn_ahead_minutes: int = 0,
        shuffle: bool = False,
        preserve_priority: bool = True,
        rng: random.Random | None = None,
    ) -> list[Card]:
        """Coleta todos os cartões pendentes de todos os baralhos, opcionalmente embaralhados."""
        cards = self.get_due_cards(
            None,
            now=now,
            learn_ahead_minutes=learn_ahead_minutes,
        )
        if shuffle:
            return shuffle_study_queue(
                cards,
                preserve_priority=preserve_priority,
                rng=rng,
            )
        return cards

    def review_card(
        self,
        card_id: int,
        rating: Rating | int,
        *,
        now: datetime | None = None,
    ) -> Card:
        """Aplica o agendador SM-2 ao cartão, registra no histórico e persiste no SQLite."""
        conn = self._require_conn()
        card = self.get_card(card_id)
        if card is None:
            raise FlashcardStoreError("Card não encontrado.")

        rate = Rating(int(rating))
        ref = ensure_utc(now)
        next_state = schedule_card(card.to_schedule_state(), rate, now=ref)
        due_iso = _to_iso(next_state.due_at or ref)
        now_iso = _to_iso(ref)

        conn.execute(
            """
            UPDATE cards
            SET state = ?, step = ?, ease_factor = ?, interval = ?,
                repetitions = ?, lapses = ?, due_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                next_state.state,
                next_state.step,
                next_state.ease_factor,
                next_state.interval,
                next_state.repetitions,
                next_state.lapses,
                due_iso,
                now_iso,
                int(card_id),
            ),
        )
        conn.execute(
            """
            INSERT INTO review_logs (card_id, deck_id, rating, ease_factor, reviewed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                int(card_id),
                int(card.deck_id),
                RATING_KEYS[rate],
                next_state.ease_factor,
                now_iso,
            ),
        )
        conn.commit()
        updated = self.get_card(card_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------ #
    # Histórico de Revisões e Estatísticas SM-2                          #
    # ------------------------------------------------------------------ #

    def list_review_logs(
        self,
        *,
        card_id: int | None = None,
        deck_id: int | None = None,
    ) -> list[ReviewLogEntry]:
        """Lista registros do histórico de revisões filtrados opcionalmente por card ou baralho."""
        if self._conn is None:
            return []
        clauses: list[str] = []
        params: list[object] = []
        if card_id is not None:
            clauses.append("card_id = ?")
            params.append(int(card_id))
        if deck_id is not None:
            clauses.append("deck_id = ?")
            params.append(int(deck_id))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"""
            SELECT id, card_id, deck_id, rating, ease_factor, reviewed_at
            FROM review_logs
            {where_sql}
            ORDER BY reviewed_at ASC, id ASC
            """,
            params,
        ).fetchall()
        return [
            ReviewLogEntry(
                id=int(r["id"]),
                card_id=int(r["card_id"]),
                deck_id=int(r["deck_id"]),
                rating=str(r["rating"]),
                ease_factor=float(r["ease_factor"]),
                reviewed_at=_from_iso(str(r["reviewed_at"])),
            )
            for r in rows
        ]

    def get_difficult_cards(
        self,
        *,
        limit: int = 10,
        deck_id: int | None = None,
    ) -> list[Card]:
        """Retorna os cards mais difíceis (lapses > 0 ou ease_factor abaixo do padrão)."""
        if self._conn is None or limit <= 0:
            return []
        if deck_id is None:
            rows = self._conn.execute(
                """
                SELECT c.*, d.name AS deck_name
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                WHERE c.lapses > 0 OR c.ease_factor < ?
                ORDER BY c.lapses DESC, c.ease_factor ASC, c.updated_at DESC, c.id ASC
                LIMIT ?
                """,
                (DEFAULT_EASE_FACTOR, int(limit)),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT c.*, d.name AS deck_name
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                WHERE c.deck_id = ?
                  AND (c.lapses > 0 OR c.ease_factor < ?)
                ORDER BY c.lapses DESC, c.ease_factor ASC, c.updated_at DESC, c.id ASC
                LIMIT ?
                """,
                (int(deck_id), DEFAULT_EASE_FACTOR, int(limit)),
            ).fetchall()
        return [self._row_to_card(r) for r in rows]

    def get_study_statistics(self, *, difficult_limit: int = 10) -> StudyStatistics:
        """Calcula estatísticas gerais de domínio, desempenho por baralho e cards mais difíceis."""
        if self._conn is None:
            return StudyStatistics()

        mastery_row = self._conn.execute(
            """
            SELECT
                COUNT(*) AS total_cards,
                COALESCE(SUM(CASE WHEN state = ? THEN 1 ELSE 0 END), 0) AS new_cards,
                COALESCE(SUM(CASE WHEN state != ? AND interval < ? THEN 1 ELSE 0 END), 0) AS learning_cards,
                COALESCE(SUM(CASE WHEN state != ? AND interval >= ? THEN 1 ELSE 0 END), 0) AS consolidated_cards
            FROM cards
            """,
            (
                STATE_NEW,
                STATE_NEW,
                CONSOLIDATED_INTERVAL_DAYS,
                STATE_NEW,
                CONSOLIDATED_INTERVAL_DAYS,
            ),
        ).fetchone()

        total_cards = int(mastery_row["total_cards"]) if mastery_row is not None else 0
        new_cards = int(mastery_row["new_cards"]) if mastery_row is not None else 0
        learning_cards = int(mastery_row["learning_cards"]) if mastery_row is not None else 0
        consolidated_cards = (
            int(mastery_row["consolidated_cards"]) if mastery_row is not None else 0
        )

        rev_row = self._conn.execute(
            """
            SELECT
                COUNT(*) AS total_reviews,
                COALESCE(SUM(CASE WHEN rating IN ('good', 'easy') THEN 1 ELSE 0 END), 0) AS positive_reviews
            FROM review_logs
            """
        ).fetchone()
        total_reviews = int(rev_row["total_reviews"]) if rev_row is not None else 0
        positive_reviews = int(rev_row["positive_reviews"]) if rev_row is not None else 0
        retention_rate = (
            round((positive_reviews / total_reviews) * 100.0, 1) if total_reviews > 0 else None
        )

        deck_rev_rows = self._conn.execute(
            """
            SELECT
                deck_id,
                COUNT(*) AS total_reviews,
                COALESCE(SUM(CASE WHEN rating IN ('good', 'easy') THEN 1 ELSE 0 END), 0) AS positive_reviews
            FROM review_logs
            GROUP BY deck_id
            """
        ).fetchall()
        rev_by_deck: dict[int, tuple[int, int]] = {
            int(r["deck_id"]): (int(r["total_reviews"]), int(r["positive_reviews"]))
            for r in deck_rev_rows
        }

        deck_rows = self._conn.execute(
            """
            SELECT
                d.id AS deck_id,
                d.name AS deck_name,
                COUNT(c.id) AS total_cards,
                AVG(c.ease_factor) AS avg_ease_factor,
                COALESCE(SUM(c.lapses), 0) AS total_lapses
            FROM decks d
            LEFT JOIN cards c ON c.deck_id = d.id
            GROUP BY d.id
            """
        ).fetchall()

        deck_stats_list: list[DeckStats] = []
        for r in deck_rows:
            did = int(r["deck_id"])
            count = int(r["total_cards"])
            avg_ease = (
                round(float(r["avg_ease_factor"]), 2)
                if r["avg_ease_factor"] is not None
                else DEFAULT_EASE_FACTOR
            )
            d_total_rev, d_pos_rev = rev_by_deck.get(did, (0, 0))
            accuracy = (
                round((d_pos_rev / d_total_rev) * 100.0, 1) if d_total_rev > 0 else None
            )
            deck_stats_list.append(
                DeckStats(
                    deck_id=did,
                    deck_name=str(r["deck_name"]),
                    total_cards=count,
                    avg_ease_factor=avg_ease,
                    total_reviews=d_total_rev,
                    positive_reviews=d_pos_rev,
                    accuracy_rate=accuracy,
                    total_lapses=int(r["total_lapses"]),
                )
            )

        deck_stats_list.sort(
            key=lambda ds: (
                ds.total_cards == 0,
                ds.avg_ease_factor,
                -ds.total_lapses,
                ds.accuracy_rate if ds.accuracy_rate is not None else 101.0,
                ds.deck_name.casefold(),
                ds.deck_id,
            )
        )

        difficult = self.get_difficult_cards(limit=difficult_limit)
        return StudyStatistics(
            total_cards=total_cards,
            new_cards=new_cards,
            learning_cards=learning_cards,
            consolidated_cards=consolidated_cards,
            total_reviews=total_reviews,
            positive_reviews=positive_reviews,
            retention_rate=retention_rate,
            deck_stats=tuple(deck_stats_list),
            difficult_cards=tuple(difficult),
        )

    def scheduled_reviews_by_date(
        self,
        *,
        today: date | None = None,
        now: datetime | None = None,
    ) -> dict[str, list[DeckReviewSummary]]:
        """Agrupa revisões pendentes por data (`YYYY-MM-DD`) e por baralho.

        Cards novos e cards vencidos em dias anteriores (atrasados) são incluídos
        na contagem do dia atual (`today`); datas futuras exibem exatamente os
        cards agendados para aquela data.
        """
        if self._conn is None:
            return {}

        if now is not None:
            tz = now.tzinfo if now.tzinfo is not None else timezone.utc
            today_date = today if today is not None else now.astimezone(tz).date()
        else:
            local_now = datetime.now().astimezone()
            tz = local_now.tzinfo
            today_date = today if today is not None else local_now.date()

        today_iso = today_date.isoformat()

        rows = self._conn.execute(
            """
            SELECT c.deck_id, d.name AS deck_name, c.state, c.due_at
            FROM cards c
            JOIN decks d ON d.id = c.deck_id
            """
        ).fetchall()

        # {iso_date: {deck_id: [deck_name, count, overdue_count]}}
        buckets: dict[str, dict[int, list[object]]] = {}
        for row in rows:
            deck_id = int(row["deck_id"])
            deck_name = str(row["deck_name"])
            state = str(row["state"])
            due_dt = _from_iso(str(row["due_at"]))
            due_date = due_dt.astimezone(tz).date()

            if state == STATE_NEW or due_date <= today_date:
                target_iso = today_iso
                is_overdue = state != STATE_NEW and due_date < today_date
            else:
                target_iso = due_date.isoformat()
                is_overdue = False

            day_map = buckets.setdefault(target_iso, {})
            entry = day_map.get(deck_id)
            if entry is None:
                day_map[deck_id] = [deck_name, 1, 1 if is_overdue else 0]
            else:
                entry[1] = int(entry[1]) + 1
                if is_overdue:
                    entry[2] = int(entry[2]) + 1

        grouped: dict[str, list[DeckReviewSummary]] = {}
        for iso_date, day_map in buckets.items():
            summaries = [
                DeckReviewSummary(
                    deck_id=deck_id,
                    deck_name=str(vals[0]),
                    count=int(vals[1]),
                    overdue_count=int(vals[2]),
                )
                for deck_id, vals in day_map.items()
            ]
            summaries.sort(key=lambda s: (-s.count, s.deck_name.casefold(), s.deck_id))
            grouped[iso_date] = summaries
        return grouped

    def reviewed_counts(
        self,
        *,
        days: int = 7,
        today: date | None = None,
        now: datetime | None = None,
    ) -> tuple[int, int]:
        """Retorna `(revisados_hoje, revisados_ultimos_N_dias)` a partir de `review_logs`."""
        if self._conn is None:
            return 0, 0
        if now is not None:
            tz = now.tzinfo if now.tzinfo is not None else timezone.utc
            today_date = today if today is not None else now.astimezone(tz).date()
        else:
            local_now = datetime.now().astimezone()
            tz = local_now.tzinfo
            today_date = today if today is not None else local_now.date()

        start_date = today_date - timedelta(days=max(days, 1) - 1)
        rows = self._conn.execute("SELECT reviewed_at FROM review_logs").fetchall()
        today_count = 0
        week_count = 0
        for row in rows:
            raw = row["reviewed_at"]
            if not raw:
                continue
            try:
                dt = datetime.fromisoformat(str(raw))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                rev_date = dt.astimezone(tz).date()
            except ValueError:
                continue
            if start_date <= rev_date <= today_date:
                week_count += 1
                if rev_date == today_date:
                    today_count += 1
        return today_count, week_count


