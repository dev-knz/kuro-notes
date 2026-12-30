"""Operações de arquivo sobre a pasta de notas (.md), subpastas e imagens."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import date, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote

from PySide6.QtCore import QDate, QFile

from . import i18n
from .drawing_model import (
    PAGE_TYPE_PDF,
    PAPER_CREAM_GOODNOTES,
    dumps_document,
    loads_document,
    normalize_portable_path,
    resolve_portable_path,
)
from .pdf_engine import create_pdf_notebook_pages

NOTE_SUFFIX = ".md"
DRAW_SUFFIX = ".taedraw"
PDF_SUFFIX = ".pdf"
# Formatos paginados abertos via PyMuPDF (`fitz.open`) e anotáveis num `.taedraw` vinculado.
EBOOK_SUFFIXES = (".epub", ".fb2", ".cbz")
PAGED_DOC_SUFFIXES = (PDF_SUFFIX, *EBOOK_SUFFIXES)
# Formatos cujo nº de páginas depende do layout do PyMuPDF (guardamos o `source_page_count` original)
REFLOWABLE_SUFFIXES = (".epub", ".fb2")
ITEM_SUFFIXES = (NOTE_SUFFIX, DRAW_SUFFIX)
BROWSE_SUFFIXES = (NOTE_SUFFIX, DRAW_SUFFIX, *PAGED_DOC_SUFFIXES)
DEFAULT_DRAWING_NAME = "Desenho sem título"
DEFAULT_NOTE_NAME = "Sem título"
DEFAULT_FOLDER_NAME = "Nova pasta"
DAILY_NOTES_DIR_NAME = "Daily"
IGNORED_DIRS = {"assets", ".assets", ".git", "__pycache__", "node_modules"}


def default_note_name() -> str:
    return i18n.tr("default.note_name")


def default_folder_name() -> str:
    return i18n.tr("default.folder_name")


def default_drawing_name() -> str:
    return i18n.tr("default.drawing_name")


def default_infinite_name() -> str:
    return i18n.tr("default.infinite_name")

# Caracteres proibidos em nomes de arquivo (cobre Linux, macOS e Windows).
_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_DAILY_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATA_URL_RE = re.compile(r"^data:image/([a-zA-Z0-9+.-]+);base64,(.+)$", re.DOTALL)
_ASSET_REF_RE = re.compile(r"assets[/\\]([^\s)\"'<>]+)")

# Cache em memória para busca rápida: Path -> (mtime_ns, tamanho_bytes, texto_casefold)
_SEARCH_CACHE: dict[Path, tuple[int, int, str]] = {}


class NoteError(Exception):
    """Erro amigável (mensagem pode ser exibida ao usuário)."""


def clear_search_cache() -> None:
    """Limpa o cache em memória utilizado pela busca rápida."""
    _SEARCH_CACHE.clear()


def _read_note_casefold_cached(path: Path) -> str:
    """Retorna o conteúdo da nota em casefold usando cache validado por mtime_ns e tamanho."""
    st = path.stat()
    cached = _SEARCH_CACHE.get(path)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    lowered = read_note(path).casefold()
    if len(_SEARCH_CACHE) > 2048:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[path] = (st.st_mtime_ns, st.st_size, lowered)
    return lowered


def natural_key(path: Path) -> tuple[list[int | str], str]:
    label = path.name if path.is_dir() else path.stem
    parts = re.split(r"(\d+)", label.casefold())
    tokens: list[int | str] = [int(p) if p.isdigit() else p for p in parts]
    return (tokens, path.name.casefold())


def is_drawing(path: Path) -> bool:
    return path.suffix.lower() == DRAW_SUFFIX


def is_pdf(path: Path) -> bool:
    return path.suffix.lower() == PDF_SUFFIX


def is_paged_document(path: Path) -> bool:
    """True para documentos paginados anotáveis: `.pdf`, `.epub`, `.fb2` e `.cbz`."""
    return path.suffix.lower() in PAGED_DOC_SUFFIXES


def is_companion_notebook(path: Path) -> bool:
    """True para o `.taedraw` oculto vinculado a um documento paginado (ex.: `.livro.epub.taedraw`)."""
    name = path.name.lower()
    return name.startswith(".") and any(name.endswith(f"{suf}{DRAW_SUFFIX}") for suf in PAGED_DOC_SUFFIXES)


def pdf_annotation_path(pdf_path: Path) -> Path:
    """Retorna o caminho do caderno `.taedraw` oculto vinculado a um documento paginado (PDF/e-book)."""
    return pdf_path.with_name(f".{pdf_path.name}{DRAW_SUFFIX}")


def ensure_pdf_notebook(pdf_path: Path) -> Path:
    """Garante que exista o `.taedraw` vinculado ao `pdf_path` e retorna o seu caminho."""
    notebook = pdf_annotation_path(pdf_path)
    if notebook.is_file():
        return notebook
    pages = create_pdf_notebook_pages(pdf_path, base_dir=pdf_path.parent)
    source_count = len(pages) if pdf_path.suffix.lower() in REFLOWABLE_SUFFIXES else None
    write_note(
        notebook,
        dumps_document(pages=pages, base_dir=notebook.parent, source_page_count=source_count),
    )
    return notebook


def _kind_label(path: Path) -> str:
    if path.is_dir():
        return i18n.tr("storage.kind.folder")
    if is_paged_document(path):
        return i18n.tr("storage.kind.pdf") if is_pdf(path) else i18n.tr("storage.kind.ebook")
    return i18n.tr("storage.kind.drawing") if is_drawing(path) else i18n.tr("storage.kind.note")


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def sort_notes(paths: list[Path], sort_by: str = "name", pinned: set[Path] | None = None) -> list[Path]:
    """Ordena notas colocando as fixadas no topo e depois A-Z ('name') ou 'recent'."""
    pinned_set = pinned or set()
    if sort_by == "recent":
        return sorted(
            paths,
            key=lambda p: (0 if p in pinned_set else 1, -_mtime(p), natural_key(p)),
        )
    return sorted(
        paths,
        key=lambda p: (0 if p in pinned_set else 1, natural_key(p)),
    )


def is_ignored_dir(path: Path) -> bool:
    return path.name.startswith(".") or path.name in IGNORED_DIRS


def list_subfolders(folder: Path) -> list[Path]:
    """Lista subpastas diretas (não ocultas e exceto assets/)."""
    try:
        dirs = [
            p for p in folder.iterdir()
            if p.is_dir() and not is_ignored_dir(p)
        ]
    except OSError:
        return []
    return sorted(dirs, key=natural_key)


def iter_all_dirs(folder: Path) -> list[Path]:
    """Retorna a pasta raiz e todas as subpastas válidas recursivamente."""
    result = [folder]
    for sub in list_subfolders(folder):
        result.extend(iter_all_dirs(sub))
    return result


def list_notes(
    folder: Path,
    recursive: bool = True,
    sort_by: str = "name",
    pinned: set[Path] | None = None,
) -> list[Path]:
    """Lista os arquivos .md, .taedraw, .pdf, .epub, .fb2 e .cbz da pasta (recursivamente ou apenas nível atual)."""
    notes: list[Path] = []
    try:
        for p in folder.iterdir():
            if p.name.startswith("."):
                continue
            if p.is_file() and p.suffix.lower() in BROWSE_SUFFIXES:
                notes.append(p)
            elif recursive and p.is_dir() and not is_ignored_dir(p):
                notes.extend(list_notes(p, recursive=True, sort_by=sort_by))
    except OSError:
        return []
    return sort_notes(notes, sort_by=sort_by, pinned=pinned)


def search_notes(folder: Path, query: str) -> set[Path]:
    """Retorna o conjunto de notas cujo título, caminho relativo ou conteúdo contém `query`."""
    q = query.strip().casefold()
    all_notes = list_notes(folder, recursive=True)
    if not q:
        return set(all_notes)
    matches: set[Path] = set()
    for note in all_notes:
        try:
            rel = note.relative_to(folder).with_suffix("").as_posix().casefold()
        except ValueError:
            rel = note.stem.casefold()
        if q in rel:
            matches.add(note)
            continue
        if is_drawing(note) or is_paged_document(note):
            continue  # desenhos e PDFs são buscados apenas pelo nome
        try:
            if q in _read_note_casefold_cached(note):
                matches.add(note)
        except OSError:
            pass
    return matches


def read_note(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="latin-1")


_CACHE_LOCK = threading.Lock()


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 8) -> None:
    """Executa `os.replace` com retentativa curta para locks transitórios no Windows (WinError 5/32)."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt >= attempts - 1:
                raise
            time.sleep(0.01 * (attempt + 1))


def write_note(path: Path, text: str) -> bool:
    """Grava de forma atômica (arquivo temporário no mesmo diretório + flush + fsync + os.replace).

    Retorna False se o conteúdo já era idêntico. Thread-safe para uso em workers de background.
    """
    try:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass

    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            os.chmod(tmp_path, path.stat().st_mode & 0o777)
        _replace_with_retry(tmp_path, path)
        try:
            st = path.stat()
            with _CACHE_LOCK:
                _SEARCH_CACHE[path] = (st.st_mtime_ns, st.st_size, text.casefold())
                _INFINITE_CACHE.pop(path, None)
        except OSError:
            with _CACHE_LOCK:
                _SEARCH_CACHE.pop(path, None)
                _INFINITE_CACHE.pop(path, None)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return True


def validate_name(name: str, is_dir: bool = False) -> str:
    """Normaliza o nome digitado pelo usuário."""
    name = name.strip()
    if not is_dir:
        for suffix in BROWSE_SUFFIXES:
            if name.lower().endswith(suffix):
                name = name[: -len(suffix)].rstrip()
                break
    if not name:
        raise NoteError(i18n.tr("storage.err.empty_name"))
    if name in {".", ".."} or name.startswith("."):
        raise NoteError(i18n.tr("storage.err.leading_dot"))
    if is_dir and name in IGNORED_DIRS:
        raise NoteError(i18n.tr("storage.err.reserved_name", name=name))
    if _INVALID_CHARS.search(name):
        raise NoteError(i18n.tr("storage.err.invalid_chars"))
    if len(name) > 200:
        raise NoteError(i18n.tr("storage.err.too_long"))
    return name


def unique_path(folder: Path, base: str, suffix: str = NOTE_SUFFIX) -> Path:
    candidate = folder / f"{base}{suffix}"
    n = 2
    while candidate.exists():
        candidate = folder / f"{base} {n}{suffix}"
        n += 1
    return candidate


def create_note(folder: Path, name: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    base = validate_name(name) if name else default_note_name()
    path = unique_path(folder, base, NOTE_SUFFIX)
    path.write_text("", encoding="utf-8")
    return path


def format_daily_note_date(target_date: date | datetime | QDate | str) -> str:
    """Normaliza uma data (date, datetime, QDate ou string ISO) para o formato 'YYYY-MM-DD'."""
    if isinstance(target_date, datetime):
        return target_date.date().isoformat()
    if isinstance(target_date, date):
        return target_date.isoformat()
    if isinstance(target_date, QDate):
        if not target_date.isValid():
            raise ValueError("Data inválida para nota diária.")
        return target_date.toString("yyyy-MM-dd")
    if isinstance(target_date, str):
        raw = target_date.strip()
        if not _DAILY_DATE_RE.match(raw):
            raise ValueError(f"Formato de data inválido: {target_date!r}")
        return date.fromisoformat(raw).isoformat()
    raise TypeError(f"Tipo de data não suportado: {type(target_date).__name__}")


def daily_note_template(
    target_date: date | datetime | QDate | str,
    *,
    language: str | None = None,
) -> str:
    """Gera o conteúdo Markdown inicial de uma Daily Note para a data informada."""
    iso = format_daily_note_date(target_date)
    goals = i18n.tr("daily_note.section.goals", language=language)
    subjects = i18n.tr("daily_note.section.subjects", language=language)
    notes = i18n.tr("daily_note.section.notes", language=language)
    return (
        f"# {iso}\n"
        "\n"
        f"## {goals}\n"
        "- [ ] \n"
        "\n"
        f"## {subjects}\n"
        "- \n"
        "\n"
        f"## {notes}\n"
    )


def daily_note_path(root_folder: Path, target_date: date | datetime | QDate | str) -> Path:
    """Retorna o caminho `Daily/YYYY-MM-DD.md` correspondente à data dentro da pasta raiz."""
    iso = format_daily_note_date(target_date)
    return root_folder / DAILY_NOTES_DIR_NAME / f"{iso}{NOTE_SUFFIX}"


def ensure_daily_note(
    root_folder: Path,
    target_date: date | datetime | QDate | str,
    *,
    language: str | None = None,
) -> Path:
    """Garante a existência da nota `Daily/YYYY-MM-DD.md`, criando a pasta e o template se necessário.

    Nunca sobrescreve uma nota diária já existente.
    """
    path = daily_note_path(root_folder, target_date)
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    write_note(path, daily_note_template(target_date, language=language))
    return path


def list_daily_note_dates(root_folder: Path | None) -> set[str]:
    """Retorna o conjunto de datas ISO ('YYYY-MM-DD') que já possuem nota em `Daily/`."""
    if root_folder is None:
        return set()
    daily_dir = root_folder / DAILY_NOTES_DIR_NAME
    if not daily_dir.is_dir():
        return set()
    dates: set[str] = set()
    try:
        for entry in daily_dir.iterdir():
            if not entry.is_file() or entry.suffix.lower() != NOTE_SUFFIX:
                continue
            stem = entry.stem
            if not _DAILY_DATE_RE.match(stem):
                continue
            try:
                dates.add(date.fromisoformat(stem).isoformat())
            except ValueError:
                continue
    except OSError:
        return set()
    return dates


_UNSET_PAPER_COLOR = object()


def create_drawing(
    folder: Path,
    name: str | None = None,
    *,
    background_color: str | None | object = _UNSET_PAPER_COLOR,
    mode: str = "paged",
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    default_name = default_infinite_name() if mode == "infinite" else default_drawing_name()
    base = validate_name(name) if name else default_name
    path = unique_path(folder, base, DRAW_SUFFIX)
    resolved_bg: str | None = (
        PAPER_CREAM_GOODNOTES
        if background_color is _UNSET_PAPER_COLOR
        else background_color  # type: ignore[assignment]
    )
    path.write_text(
        dumps_document([], background_color=resolved_bg, mode=mode),
        encoding="utf-8",
    )
    return path


_INFINITE_CACHE: dict[Path, tuple[int, bool]] = {}


def is_infinite_drawing(path: Path) -> bool:
    """Retorna True se o arquivo `.taedraw` estiver configurado com `mode: "infinite"`."""
    if not is_drawing(path):
        return False
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return False
    cached = _INFINITE_CACHE.get(path)
    if cached is not None and cached[0] == mtime_ns:
        return cached[1]
    result = False
    try:
        raw = path.read_text(encoding="utf-8")
        if '"infinite"' in raw:
            import json as _json

            parsed = _json.loads(raw)
            result = isinstance(parsed, dict) and parsed.get("mode") == "infinite"
    except (OSError, ValueError):
        result = False
    _INFINITE_CACHE[path] = (mtime_ns, result)
    return result


def create_subfolder(parent: Path, name: str | None = None) -> Path:
    base = validate_name(name, is_dir=True) if name else default_folder_name()
    path = unique_path(parent, base, suffix="")
    path.mkdir(parents=True, exist_ok=False)
    return path


def _rewrite_pdf_reference(notebook_path: Path, old_pdf: Path, new_pdf: Path) -> None:
    """Atualiza `pdf_path` interno de um caderno vinculado quando o PDF é renomeado."""
    try:
        doc = loads_document(read_note(notebook_path))
    except Exception:  # noqa: BLE001
        return
    changed = False
    base_dir = notebook_path.parent
    old_resolved = old_pdf.resolve()
    new_stored = normalize_portable_path(new_pdf, base_dir=base_dir)
    for page in doc.pages:
        if page.type != PAGE_TYPE_PDF or not page.pdf_path:
            continue
        resolved = resolve_portable_path(page.pdf_path, base_dir=base_dir)
        raw_name = PureWindowsPath(page.pdf_path).name
        if (
            raw_name == old_pdf.name
            or (resolved is not None and resolved.resolve() == old_resolved)
        ):
            page.pdf_path = new_stored
            changed = True
    if changed:
        try:
            write_note(
                notebook_path,
                dumps_document(
                    background=doc.background,
                    pages=doc.pages,
                    background_color=doc.background_color,
                    mode=doc.mode,
                    base_dir=base_dir,
                    source_page_count=doc.source_page_count,
                ),
            )
        except OSError:
            pass


def rename_note(path: Path, new_name: str) -> Path:
    is_dir = path.is_dir()
    name = validate_name(new_name, is_dir=is_dir)
    suffix = path.suffix if path.suffix.lower() in BROWSE_SUFFIXES else NOTE_SUFFIX
    target = path.with_name(name if is_dir else f"{name}{suffix}")
    if target == path:
        return path
    same_file = target.exists() and path.exists() and target.samefile(path)
    if target.exists() and not same_file:
        kind = _kind_label(path)
        raise NoteError(i18n.tr("storage.err.duplicate_rename", kind=kind, name=name))
    _SEARCH_CACHE.pop(path, None)
    old_companion = pdf_annotation_path(path) if (not is_dir and is_paged_document(path)) else None
    os.replace(path, target)
    if old_companion is not None and old_companion.is_file():
        new_companion = pdf_annotation_path(target)
        os.replace(old_companion, new_companion)
        _rewrite_pdf_reference(new_companion, path, target)
    return target


def _iter_asset_holders(directory: Path) -> list[Path]:
    """Retorna todos os arquivos (.md, .taedraw e cadernos ocultos de PDF) em `directory`."""
    holders: list[Path] = []
    try:
        for p in directory.iterdir():
            if not p.is_file():
                continue
            if p.suffix.lower() in ITEM_SUFFIXES and (not p.name.startswith(".") or is_companion_notebook(p)):
                holders.append(p)
    except OSError:
        return []
    return holders


def _normalize_asset_ref_name(raw_ref: str) -> str:
    """Decodifica URL-encoding, remove ?query/#fragment e normaliza separadores para obter o nome do asset."""
    cleaned = raw_ref.split("#", 1)[0].split("?", 1)[0]
    cleaned = unquote(cleaned).replace("\\", "/")
    return PurePosixPath(cleaned).name


def _rewrite_asset_refs(content: str, renamed: dict[str, str]) -> str:
    """Atualiza referências `assets/<nome>` no conteúdo quando um asset é renomeado na migração."""
    if not renamed:
        return content

    def _replace(match: re.Match[str]) -> str:
        full = match.group(0)
        raw_ref = match.group(1)
        old_name = _normalize_asset_ref_name(raw_ref)
        new_name = renamed.get(old_name)
        if not new_name:
            return full
        # Preserva ?query ou #fragment se existirem na referência original
        suffix = ""
        for sep in ("?", "#"):
            idx = raw_ref.find(sep)
            if idx != -1:
                suffix = raw_ref[idx:]
                break
        return f"assets/{new_name}{suffix}"

    return _ASSET_REF_RE.sub(_replace, content)


def _migrate_note_assets(note_path: Path, old_dir: Path, new_dir: Path) -> None:
    """Migra imagens locais de `old_dir/assets/` para `new_dir/assets/` ao mover uma nota."""
    if old_dir == new_dir:
        return
    old_assets = old_dir / "assets"
    if not old_assets.is_dir():
        return
    try:
        content = read_note(note_path)
    except OSError:
        return
    referenced = {
        name
        for m in _ASSET_REF_RE.findall(content)
        if (name := _normalize_asset_ref_name(m))
    }
    if not referenced:
        return

    # Verifica quais assets ainda são usados por outras notas/desenhos em old_dir
    still_used: set[str] = set()
    for sibling in _iter_asset_holders(old_dir):
        if sibling == note_path:
            continue
        try:
            still_used.update(
                name
                for m in _ASSET_REF_RE.findall(read_note(sibling))
                if (name := _normalize_asset_ref_name(m))
            )
        except OSError:
            pass

    new_assets = new_dir / "assets"
    renamed_assets: dict[str, str] = {}
    for asset_name in sorted(referenced):
        src = old_assets / asset_name
        if not src.is_file():
            continue
        new_assets.mkdir(parents=True, exist_ok=True)
        dst = new_assets / asset_name
        if not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError:
                continue
            if dst.is_file() and asset_name not in still_used:
                try:
                    src.unlink()
                except OSError:
                    pass
        else:
            try:
                same_content = dst.is_file() and src.read_bytes() == dst.read_bytes()
            except OSError:
                same_content = False
            if same_content:
                if asset_name not in still_used:
                    try:
                        src.unlink()
                    except OSError:
                        pass
            else:
                new_dst = unique_path(new_assets, dst.stem, suffix=dst.suffix)
                try:
                    shutil.copy2(src, new_dst)
                except OSError:
                    continue
                if new_dst.is_file():
                    renamed_assets[asset_name] = new_dst.name
                    if asset_name not in still_used:
                        try:
                            src.unlink()
                        except OSError:
                            pass

    if renamed_assets:
        updated_content = _rewrite_asset_refs(content, renamed_assets)
        if updated_content != content:
            try:
                write_note(note_path, updated_content)
            except OSError:
                pass


def move_item(path: Path, target_dir: Path) -> Path:
    """Move uma nota (.md), desenho (.taedraw), PDF (.pdf) ou subpasta para `target_dir`, migrando assets."""
    if not path.exists():
        raise NoteError(i18n.tr("storage.err.source_missing"))
    if not target_dir.is_dir():
        raise NoteError(i18n.tr("storage.err.invalid_dest"))

    old_dir = path.parent
    if old_dir == target_dir:
        return path

    is_dir = path.is_dir()
    if is_dir and (target_dir == path or target_dir.is_relative_to(path)):
        raise NoteError(i18n.tr("storage.err.move_into_self"))

    target = target_dir / path.name
    if target.exists():
        kind = _kind_label(path)
        label = path.name if is_dir else path.stem
        raise NoteError(i18n.tr("storage.err.duplicate_move", kind=kind, name=label))

    companion = pdf_annotation_path(path) if (not is_dir and is_paged_document(path)) else None
    if not is_dir and path.suffix.lower() in ITEM_SUFFIXES:
        _migrate_note_assets(path, old_dir, target_dir)
    elif companion is not None and companion.is_file():
        _migrate_note_assets(companion, old_dir, target_dir)

    _SEARCH_CACHE.pop(path, None)
    shutil.move(str(path), str(target))
    if companion is not None and companion.is_file():
        dst_companion = pdf_annotation_path(target)
        if not dst_companion.exists():
            shutil.move(str(companion), str(dst_companion))
    return target


def _trash_single(path: Path) -> None:
    if not path.exists():
        return
    _SEARCH_CACHE.pop(path, None)
    ok = QFile.moveToTrash(str(path))
    if isinstance(ok, tuple):
        ok = ok[0]
    if not ok and path.exists():
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def delete_note(path: Path) -> None:
    """Move nota, desenho, PDF (com caderno vinculado) ou subpasta para a lixeira do sistema."""
    if not path.exists():
        return
    companion = pdf_annotation_path(path) if (not path.is_dir() and is_paged_document(path)) else None
    _trash_single(path)
    if companion is not None and companion.exists():
        _trash_single(companion)


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def save_image_bytes(base_dir: Path, raw: bytes, ext: str = "png") -> str:
    """Salva bytes de imagem em `<base_dir>/assets/` e retorna o caminho relativo."""
    clean_ext = ext.lstrip(".").lower() or "png"
    if clean_ext == "jpeg":
        clean_ext = "jpg"
    if clean_ext in {"svg", "svg+xml"}:
        raise NoteError(i18n.tr("storage.err.svg_blocked"))
    assets_dir = base_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    digest = hashlib.sha256(raw).hexdigest()[:6]
    stem = f"img-{stamp}-{digest}"
    target = unique_path(assets_dir, stem, suffix=f".{clean_ext}")
    target.write_bytes(raw)
    return (Path("assets") / target.name).as_posix()


def copy_image_file(base_dir: Path, src_path: Path) -> str:
    """Copia um arquivo de imagem externo para `<base_dir>/assets/` e retorna o caminho relativo."""
    if not src_path.is_file():
        raise NoteError(i18n.tr("storage.err.image_not_found"))
    suffix = src_path.suffix.lower()
    if suffix == ".svg":
        raise NoteError(i18n.tr("storage.err.svg_blocked"))
    if suffix not in IMAGE_SUFFIXES:
        raise NoteError(i18n.tr("storage.err.image_unsupported"))
    return save_image_bytes(base_dir, src_path.read_bytes(), ext=suffix.lstrip("."))


def save_image(base_dir: Path, data_url: str, hint_name: str = "") -> str:
    """Salva uma imagem (data URL base64) em `<base_dir>/assets/` e retorna o caminho relativo."""
    match = _DATA_URL_RE.match(data_url.strip())
    if not match:
        raise NoteError(i18n.tr("storage.err.image_invalid"))
    fmt, b64_data = match.groups()
    fmt_lower = fmt.lower()
    if fmt_lower in {"svg", "svg+xml"}:
        raise NoteError(i18n.tr("storage.err.svg_blocked"))
    ext_map = {"jpeg": "jpg", "webp": "webp", "gif": "gif", "png": "png", "bmp": "bmp"}
    ext = ext_map.get(fmt_lower, "png")
    raw = base64.b64decode(b64_data)
    return save_image_bytes(base_dir, raw, ext=ext)


def find_orphan_assets(root_folder: Path) -> list[Path]:
    """Lista imagens em `assets/` que não são referenciadas por nenhuma nota, desenho ou PDF anotado."""
    if not root_folder.is_dir():
        return []

    referenced_names: set[str] = set()
    for directory in iter_all_dirs(root_folder):
        for holder in _iter_asset_holders(directory):
            try:
                content = read_note(holder)
            except OSError:
                continue
            for match in _ASSET_REF_RE.findall(content):
                name = _normalize_asset_ref_name(match)
                if name:
                    referenced_names.add(name)

    orphans: list[Path] = []
    for directory in iter_all_dirs(root_folder):
        assets_dir = directory / "assets"
        if not assets_dir.is_dir():
            continue
        try:
            entries = sorted(assets_dir.iterdir(), key=natural_key)
        except OSError:
            continue
        for asset in entries:
            if asset.name.startswith(".") or not asset.is_file():
                continue
            if asset.name not in referenced_names:
                orphans.append(asset)

    return orphans


def clean_orphan_assets(root_folder: Path) -> list[Path]:
    """Move para a lixeira imagens em `assets/` que não são referenciadas por nenhuma nota, desenho ou PDF anotado."""
    orphans = find_orphan_assets(root_folder)
    if not orphans:
        return []

    removed: list[Path] = []
    touched_dirs: set[Path] = set()
    for asset in orphans:
        delete_note(asset)
        removed.append(asset)
        touched_dirs.add(asset.parent)

    for assets_dir in touched_dirs:
        try:
            if assets_dir.is_dir() and not any(assets_dir.iterdir()):
                assets_dir.rmdir()
        except OSError:
            pass

    return removed
