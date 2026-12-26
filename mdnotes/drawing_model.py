"""Modelo do formato `.taedraw` (JSON): traços vetoriais com pressão, cores adaptáveis ao tema."""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

FORMAT_NAME = "taedraw"
FORMAT_VERSION = 2

# Dimensões lógicas padrão da página (proporção A4 espaçosa estilo GoodNotes: 1240 x 1754).
PAGE_WIDTH = 1240.0
DEFAULT_BLANK_PAGE_HEIGHT = 1754.0
PAGE_TYPE_BLANK = "blank"
PAGE_TYPE_PDF = "pdf"
PAGE_TYPES: tuple[str, ...] = (PAGE_TYPE_BLANK, PAGE_TYPE_PDF)

MODE_PAGED = "paged"
MODE_INFINITE = "infinite"
DRAWING_MODES: tuple[str, ...] = (MODE_PAGED, MODE_INFINITE)

# Cores sóbrias; "ink" (preto/branco) se adapta ao tema. Valores: (claro, escuro).
COLOR_TOKENS: dict[str, tuple[str, str]] = {
    "ink": ("#0d0e11", "#ebebe8"),
    "blue": ("#3f6f9f", "#6fa0d1"),
    "green": ("#3f846b", "#63ab8f"),
    "orange": ("#c07a2c", "#d99a4e"),
    "red": ("#c45544", "#e07a6a"),
    "purple": ("#7c59a8", "#a887d4"),
}
DEFAULT_COLOR = "ink"
DEFAULT_PALETTE_SLOTS: tuple[str, ...] = tuple(COLOR_TOKENS.keys())

WIDTH_THIN = 2.2
WIDTH_MEDIUM = 3.5
WIDTH_HIGHLIGHTER = 16.0
HIGHLIGHTER_ALPHA = 0.36

PEN_WIDTH_MIN = 0.6
PEN_WIDTH_MAX = 12.0
DEFAULT_PEN_WIDTH = WIDTH_MEDIUM
DEFAULT_PRESSURE_SENSITIVITY = 75   # 0% a 100%
DEFAULT_PRESSURE_CURVE = 0          # -50 (macia) a +50 (firme)
DEFAULT_SMOOTHING = 25              # 0% a 100%
DEFAULT_SHAPE_SNAP = True           # Ajuste automático de formas (Desenhar e Segurar)
DEFAULT_SCRIBBLE_ERASE = True       # Riscar em zigue-zague para apagar (Scribble-to-Erase)
DEFAULT_SIDE_BUTTON_ERASER = False  # Botão lateral da caneta como borracha temporária (opcional)
MIN_PRESSURE_WIDTH_RATIO = 0.15

BRUSH_PEN = "pen"
BRUSH_CHALK = "chalk"
BRUSH_STYLES: tuple[str, ...] = (BRUSH_PEN, BRUSH_CHALK)
DEFAULT_BRUSH_STYLE = BRUSH_PEN

BACKGROUNDS: tuple[str, ...] = ("plain", "dots", "lines", "grid")
DEFAULT_BACKGROUND = "dots"

DEFAULT_GRID_SPACING = 48
GRID_SPACING_MIN = 16
GRID_SPACING_MAX = 128
GRID_SPACING_PRESETS: tuple[tuple[str, int], ...] = (
    ("Estreita", 32),
    ("Padrão", 48),
    ("Larga", 64),
)

PAPER_LIGHT_DEFAULT = "#ffffff"
PAPER_DARK_DEFAULT = "#1e2128"
PAPER_CREAM_GOODNOTES = "#faf6ee"
PAPER_CHALKBOARD_GREEN = "#2b4236"
PAPER_COLOR_PRESETS: tuple[tuple[str, str | None], ...] = (
    ("Tema", None),
    ("Creme", PAPER_CREAM_GOODNOTES),
    ("Branco", PAPER_LIGHT_DEFAULT),
    ("Escuro", PAPER_DARK_DEFAULT),
    ("Lousa", PAPER_CHALKBOARD_GREEN),
)

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX_SHORT_RE = re.compile(r"^#[0-9a-fA-F]{3}$")


class DrawingFormatError(Exception):
    """Arquivo .taedraw inválido ou corrompido."""


def new_stroke_id() -> str:
    return uuid.uuid4().hex[:12]


def normalize_hex_color(value: object, *, allow_short: bool = True) -> str | None:
    """Normaliza uma cor hexadecimal ('#RRGGBB', 'RRGGBB', ou '#RGB'/'RGB') para '#rrggbb'."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not cleaned.startswith("#"):
        cleaned = f"#{cleaned}"
    if _HEX_RE.match(cleaned):
        return cleaned.lower()
    if allow_short and _HEX_SHORT_RE.match(cleaned):
        r, g, b = cleaned[1], cleaned[2], cleaned[3]
        return f"#{r}{r}{g}{g}{b}{b}".lower()
    return None


def normalize_background_color(value: object) -> str | None:
    """Normaliza a cor de fundo de uma página/caderno (`None` = seguir padrão do tema)."""
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned or cleaned in ("theme", "default", "auto"):
        return None
    return normalize_hex_color(cleaned, allow_short=True)


def normalize_grid_spacing(value: object, *, fallback: int = DEFAULT_GRID_SPACING) -> int:
    """Normaliza o espaçamento da pauta/grade/pontilhado em px lógicos (`[16, 128]`)."""
    if value is None or isinstance(value, bool):
        return fallback
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(numeric):
        return fallback
    return max(GRID_SPACING_MIN, min(GRID_SPACING_MAX, int(round(numeric))))


def relative_luminance(hex_color: str) -> float:
    """Calcula a luminância relativa percebida em [0.0, 1.0] para uma cor '#rrggbb'."""
    norm = normalize_hex_color(hex_color, allow_short=True)
    if norm is None:
        return 1.0
    r = int(norm[1:3], 16) / 255.0
    g = int(norm[3:5], 16) / 255.0
    b = int(norm[5:7], 16) / 255.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def is_dark_color(hex_color: str) -> bool:
    """Retorna True se a cor de fundo for escura (luminância relativa < 0.42)."""
    return relative_luminance(hex_color) < 0.42


def adaptive_pattern_color(paper_hex: str) -> str:
    """Calcula uma cor sutil e legível para pautas, pontos e grades a partir da luminância do papel.

    Em papéis claros (ex.: #ffffff, #faf6ee) mistura suavemente com cinza-chumbo (#3b3a36);
    em papéis escuros (ex.: #1e2128) mistura suavemente com cinza-grafite claro (#c4c4c0).
    """
    norm = normalize_hex_color(paper_hex, allow_short=True) or PAPER_LIGHT_DEFAULT
    r = int(norm[1:3], 16)
    g = int(norm[3:5], 16)
    b = int(norm[5:7], 16)
    if is_dark_color(norm):
        tr, tg, tb, factor = 0xC4, 0xC4, 0xC0, 0.17
    else:
        tr, tg, tb, factor = 0x3B, 0x3A, 0x36, 0.17
    inv = 1.0 - factor
    nr = max(0, min(255, round(r * inv + tr * factor)))
    ng = max(0, min(255, round(g * inv + tg * factor)))
    nb = max(0, min(255, round(b * inv + tb * factor)))
    return f"#{nr:02x}{ng:02x}{nb:02x}"


def normalize_palette_slot(value: object, fallback: str) -> str:
    """Valida um slot da paleta (token nomeado de COLOR_TOKENS ou '#rrggbb')."""
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned in COLOR_TOKENS:
            return cleaned
        hex_val = normalize_hex_color(cleaned, allow_short=False)
        if hex_val is not None:
            return hex_val
    return fallback


def dumps_color_palette(slots: list[str] | tuple[str, ...]) -> str:
    """Serializa os slots de cor da barra flutuante em JSON normalizado."""
    normalized = [
        normalize_palette_slot(slots[i] if i < len(slots) else default, default)
        for i, default in enumerate(DEFAULT_PALETTE_SLOTS)
    ]
    return json.dumps(normalized, ensure_ascii=False)


def loads_color_palette(raw: str) -> list[str]:
    """Restaura a lista de slots de cor da barra flutuante a partir de JSON salvo."""
    defaults = list(DEFAULT_PALETTE_SLOTS)
    if not raw or not raw.strip():
        return defaults
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return defaults
    if not isinstance(parsed, list):
        return defaults
    return [
        normalize_palette_slot(parsed[i] if i < len(parsed) else default, default)
        for i, default in enumerate(defaults)
    ]


def resolve_color(color: str, dark: bool) -> str:
    """Converte um token de cor (ou '#rrggbb') na cor real para o tema atual."""
    if color in COLOR_TOKENS:
        light_hex, dark_hex = COLOR_TOKENS[color]
        return dark_hex if dark else light_hex
    if _HEX_RE.match(color or ""):
        return color
    light_hex, dark_hex = COLOR_TOKENS[DEFAULT_COLOR]
    return dark_hex if dark else light_hex


def normalize_brush_style(value: object) -> str:
    """Normaliza o estilo de pincel para um valor suportado (`pen` ou `chalk`)."""
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in BRUSH_STYLES:
            return cleaned
    return DEFAULT_BRUSH_STYLE


@dataclass
class Stroke:
    id: str
    color: str
    width: float
    highlighter: bool
    points: list[tuple[float, float, float]] | tuple[tuple[float, float, float], ...] = field(
        default_factory=list
    )  # (x, y, pressão)
    brush: str = DEFAULT_BRUSH_STYLE

    @property
    def is_chalk(self) -> bool:
        return not self.highlighter and self.brush == BRUSH_CHALK

    def to_dict(self) -> dict:
        data: dict = {
            "id": self.id,
            "cor": self.color,
            "espessura_base": round(float(self.width), 2),
            "is_highlighter": bool(self.highlighter),
            "pontos": [[round(x, 2), round(y, 2), round(p, 3)] for x, y, p in self.points],
        }
        brush = normalize_brush_style(self.brush)
        if not self.highlighter and brush != DEFAULT_BRUSH_STYLE:
            data["brush"] = brush
        return data

    @classmethod
    def from_dict(cls, data: object) -> "Stroke":
        if not isinstance(data, dict):
            raise DrawingFormatError("Traço inválido.")
        try:
            raw_points = data["pontos"]
            points: list[tuple[float, float, float]] = []
            for pt in raw_points:
                x, y, p = float(pt[0]), float(pt[1]), float(pt[2])
                if not all(math.isfinite(v) for v in (x, y, p)):
                    raise ValueError("ponto não finito")
                points.append((x, y, min(1.0, max(0.0, p))))
            width = float(data["espessura_base"])
            if not math.isfinite(width) or width <= 0:
                raise ValueError("espessura inválida")
            highlighter = bool(data.get("is_highlighter", False))
            brush = (
                DEFAULT_BRUSH_STYLE
                if highlighter
                else normalize_brush_style(data.get("brush", DEFAULT_BRUSH_STYLE))
            )
            return cls(
                id=str(data["id"]),
                color=str(data.get("cor", DEFAULT_COLOR)),
                width=width,
                highlighter=highlighter,
                points=tuple(points),
                brush=brush,
            )
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise DrawingFormatError(f"Traço inválido: {exc}") from exc


def is_windows_absolute_path(raw: str) -> bool:
    """Retorna True para caminhos absolutos Windows (letra de unidade `C:\\...`/`C:/...` ou UNC `\\\\srv\\share`)."""
    cleaned = raw.strip()
    if not cleaned:
        return False
    win = PureWindowsPath(cleaned)
    return bool(win.drive) or cleaned.startswith("\\\\")


def normalize_portable_path(raw_path: str | PurePath | None, base_dir: PurePath | None = None) -> str:
    """Normaliza um caminho (PDF ou asset) para armazenamento portável em formato POSIX no `.taedraw`.

    - Se `raw_path` estiver dentro da árvore de `base_dir`, grava sempre como relativo POSIX (`.as_posix()`).
    - Converte separadores Windows (`\\`) e mistos para POSIX (`/`) via `PureWindowsPath`/`PurePosixPath`.
    """
    if raw_path is None:
        return ""
    raw_str = str(raw_path).strip()
    if not raw_str:
        return ""

    # Simulação pura ou caminho explícito Windows quando base_dir também é PureWindowsPath
    if isinstance(base_dir, PureWindowsPath):
        win_target = raw_path if isinstance(raw_path, PureWindowsPath) else PureWindowsPath(raw_str)
        if win_target.is_absolute():
            try:
                return win_target.relative_to(base_dir).as_posix()
            except ValueError:
                return win_target.as_posix()
        return win_target.as_posix()

    if is_windows_absolute_path(raw_str):
        local = Path(raw_str)
        if isinstance(base_dir, Path) and local.is_absolute():
            try:
                return local.resolve().relative_to(base_dir.resolve()).as_posix()
            except (ValueError, OSError):
                return local.resolve().as_posix()
        return PureWindowsPath(raw_str).as_posix()

    if raw_str.startswith("/"):
        local = Path(raw_str)
        if isinstance(base_dir, Path) and local.is_absolute():
            try:
                return local.resolve().relative_to(base_dir.resolve()).as_posix()
            except (ValueError, OSError):
                return local.resolve().as_posix()
        return PurePosixPath(raw_str).as_posix()

    # Caminho relativo (POSIX, Windows com `\` ou misto) -> normaliza partes via PureWindowsPath
    rel_parts = PureWindowsPath(raw_str).parts
    if not rel_parts:
        return ""
    return PurePosixPath(*rel_parts).as_posix()


def resolve_portable_path(raw_path: str | PurePath | None, base_dir: Path | None = None) -> Path | None:
    """Resolve um caminho salvo no `.taedraw` (POSIX `/`, Windows `\\` ou misto) em `Path` local.

    Suporta pastas sincronizadas entre Linux e Windows: resolve caminhos relativos independente
    do separador usado ao salvar e, para caminhos absolutos de outro SO, tenta localizar o arquivo
    pelo nome em `base_dir`.
    """
    if raw_path is None:
        return None
    raw_str = str(raw_path).strip()
    if not raw_str:
        return None

    if is_windows_absolute_path(raw_str):
        win = PureWindowsPath(raw_str)
        local = Path(raw_str)
        if local.is_absolute() and local.is_file():
            return local
        if base_dir is not None and win.name:
            sibling = base_dir / win.name
            if sibling.is_file():
                return sibling
        return local if local.is_absolute() else Path(win.as_posix())

    if raw_str.startswith("/"):
        local = Path(raw_str)
        if local.is_file():
            return local
        if base_dir is not None:
            posix_name = PurePosixPath(raw_str).name
            if posix_name:
                sibling = base_dir / posix_name
                if sibling.is_file():
                    return sibling
        return local

    rel_parts = PureWindowsPath(raw_str).parts
    rel = Path(*rel_parts) if rel_parts else Path(raw_str)
    if base_dir is not None:
        return base_dir / rel
    return rel


def new_image_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class DrawingImage:
    id: str
    src: str        # caminho relativo (ex.: "assets/img-20261202-122000.png")
    x: float
    y: float
    width: float
    height: float

    def to_dict(self, base_dir: PurePath | None = None) -> dict:
        return {
            "id": self.id,
            "src": normalize_portable_path(self.src, base_dir=base_dir),
            "x": round(float(self.x), 2),
            "y": round(float(self.y), 2),
            "largura": round(float(self.width), 2),
            "altura": round(float(self.height), 2),
        }

    @classmethod
    def from_dict(cls, data: object) -> "DrawingImage":
        if not isinstance(data, dict):
            raise DrawingFormatError("Imagem inválida.")
        try:
            src = str(data["src"]).strip()
            if not src:
                raise ValueError("caminho de imagem vazio")
            x = float(data["x"])
            y = float(data["y"])
            width = float(data["largura"])
            height = float(data["altura"])
            if not all(math.isfinite(v) for v in (x, y, width, height)) or width <= 0 or height <= 0:
                raise ValueError("geometria de imagem inválida")
            return cls(
                id=str(data["id"]),
                src=src,
                x=x,
                y=y,
                width=width,
                height=height,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise DrawingFormatError(f"Imagem inválida: {exc}") from exc


DEFAULT_TAPE_WIDTH = 22.0
MIN_TAPE_WIDTH = 8.0
MAX_TAPE_WIDTH = 120.0
DEFAULT_TAPE_COLOR = "#d9ccb4"
TAPE_STYLE_STRIPED = "striped"
TAPE_STYLE_SOLID = "solid"
TAPE_STYLES = (TAPE_STYLE_STRIPED, TAPE_STYLE_SOLID)


def new_tape_id() -> str:
    return f"t_{uuid.uuid4().hex[:10]}"


def normalize_tape_color(value: object, fallback: str = DEFAULT_TAPE_COLOR) -> str:
    """Valida cor hexadecimal `#rrggbb` para fita de oclusão, com fallback seguro."""
    if isinstance(value, str):
        raw = value.strip().lower()
        if len(raw) == 7 and raw.startswith("#") and all(c in "0123456789abcdef" for c in raw[1:]):
            return raw
    return fallback


def normalize_tape_width(value: object, fallback: float = DEFAULT_TAPE_WIDTH) -> float:
    """Valida e limita a largura da fita de oclusão."""
    try:
        w = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(w):
        return fallback
    return round(max(MIN_TAPE_WIDTH, min(MAX_TAPE_WIDTH, w)), 2)


@dataclass
class OcclusionTape:
    """Fita de oclusão estilo Goodnotes para cobrir/revelar conteúdo em PDFs e cadernos."""

    id: str
    p0: tuple[float, float]
    p1: tuple[float, float]
    width: float = DEFAULT_TAPE_WIDTH
    color: str = DEFAULT_TAPE_COLOR
    revealed: bool = False
    style: str = TAPE_STYLE_STRIPED

    def to_dict(self) -> dict:
        out: dict = {
            "id": self.id,
            "p0": [round(float(self.p0[0]), 2), round(float(self.p0[1]), 2)],
            "p1": [round(float(self.p1[0]), 2), round(float(self.p1[1]), 2)],
            "width": normalize_tape_width(self.width),
            "color": normalize_tape_color(self.color),
            "revealed": bool(self.revealed),
        }
        if self.style in TAPE_STYLES and self.style != TAPE_STYLE_STRIPED:
            out["style"] = self.style
        return out

    @classmethod
    def from_dict(cls, data: object) -> "OcclusionTape":
        if not isinstance(data, dict):
            raise DrawingFormatError("Fita de oclusão inválida.")
        try:
            tid = str(data.get("id") or new_tape_id()).strip() or new_tape_id()
            raw_p0 = data["p0"]
            raw_p1 = data["p1"]
            if (
                not isinstance(raw_p0, (list, tuple))
                or not isinstance(raw_p1, (list, tuple))
                or len(raw_p0) < 2
                or len(raw_p1) < 2
            ):
                raise ValueError("extremidades p0/p1 inválidas")
            x0, y0 = float(raw_p0[0]), float(raw_p0[1])
            x1, y1 = float(raw_p1[0]), float(raw_p1[1])
            if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                raise ValueError("coordenadas não finitas")
            width = normalize_tape_width(data.get("width", DEFAULT_TAPE_WIDTH))
            color = normalize_tape_color(data.get("color", DEFAULT_TAPE_COLOR))
            revealed = bool(data.get("revealed", False))
            raw_style = str(data.get("style", TAPE_STYLE_STRIPED))
            style = raw_style if raw_style in TAPE_STYLES else TAPE_STYLE_STRIPED
            return cls(
                id=tid,
                p0=(round(x0, 2), round(y0, 2)),
                p1=(round(x1, 2), round(y1, 2)),
                width=width,
                color=color,
                revealed=revealed,
                style=style,
            )
        except DrawingFormatError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise DrawingFormatError(f"Fita de oclusão inválida: {exc}") from exc


def new_page_id() -> str:
    return f"p_{uuid.uuid4().hex[:10]}"


def _page_required_height(
    strokes: list[Stroke],
    images: list[DrawingImage],
    tapes: list[OcclusionTape] | None = None,
    base_height: float = DEFAULT_BLANK_PAGE_HEIGHT,
) -> float:
    max_y = 0.0
    for st in strokes:
        for _x, y, _p in st.points:
            if y > max_y:
                max_y = y
    for img in images:
        bottom = img.y + img.height
        if bottom > max_y:
            max_y = bottom
    for tp in tapes or ():
        bottom = max(tp.p0[1], tp.p1[1]) + tp.width * 0.5
        if bottom > max_y:
            max_y = bottom
    return max(base_height, round(max_y + 120.0, 2)) if max_y > base_height - 40.0 else base_height


@dataclass
class DrawingPage:
    """Página individual de um caderno `.taedraw` (folha em branco/pautada ou página de PDF)."""

    page_id: str
    type: str = PAGE_TYPE_BLANK             # "blank" ou "pdf"
    pdf_path: str | None = None             # caminho relativo ou absoluto para o PDF base
    pdf_page_index: int | None = None       # índice 0-based da página no PDF
    width: float = PAGE_WIDTH
    height: float = DEFAULT_BLANK_PAGE_HEIGHT
    background: str | None = None           # opcional por página; None herda o fundo do caderno
    background_color: str | None = None     # opcional por página (somente blank); None herda caderno/tema
    grid_spacing: int | None = None         # opcional por página (somente blank); None herda o espaçamento do caderno
    strokes: list[Stroke] = field(default_factory=list)
    images: list[DrawingImage] = field(default_factory=list)
    tapes: list[OcclusionTape] = field(default_factory=list)

    def to_dict(
        self,
        base_dir: PurePath | None = None,
        stroke_dicts: list[dict] | tuple[dict, ...] | None = None,
    ) -> dict:
        page_type = self.type if self.type in PAGE_TYPES else PAGE_TYPE_BLANK
        out: dict = {
            "page_id": self.page_id,
            "type": page_type,
            "width": round(float(self.width), 2),
            "height": round(float(self.height), 2),
            "strokes": list(stroke_dicts) if stroke_dicts is not None else [s.to_dict() for s in self.strokes],
        }
        if page_type == PAGE_TYPE_PDF:
            out["pdf_path"] = normalize_portable_path(self.pdf_path, base_dir=base_dir)
            out["pdf_page_index"] = int(self.pdf_page_index or 0)
        if self.background in BACKGROUNDS:
            out["background"] = self.background
        bg_color = normalize_background_color(self.background_color)
        if page_type != PAGE_TYPE_PDF and bg_color is not None:
            out["background_color"] = bg_color
        if page_type != PAGE_TYPE_PDF and self.grid_spacing is not None:
            out["grid_spacing"] = normalize_grid_spacing(self.grid_spacing)
        if self.images:
            out["images"] = [img.to_dict(base_dir=base_dir) for img in self.images]
        if self.tapes:
            out["tapes"] = [t.to_dict() for t in self.tapes]
        return out

    @classmethod
    def from_dict(cls, data: object) -> "DrawingPage":
        if not isinstance(data, dict):
            raise DrawingFormatError("Página inválida.")
        try:
            page_id = str(data.get("page_id") or new_page_id()).strip() or new_page_id()
            page_type = str(data.get("type", PAGE_TYPE_BLANK))
            if page_type not in PAGE_TYPES:
                raise ValueError(f"tipo de página desconhecido: {page_type}")

            pdf_path: str | None = None
            pdf_page_index: int | None = None
            if page_type == PAGE_TYPE_PDF:
                raw_pdf = str(data.get("pdf_path", "")).strip()
                if not raw_pdf:
                    raise ValueError("pdf_path obrigatório para página PDF")
                pdf_path = raw_pdf
                pdf_page_index = int(data["pdf_page_index"])
                if pdf_page_index < 0:
                    raise ValueError("pdf_page_index negativo")

            width = float(data.get("width", PAGE_WIDTH))
            height = float(data.get("height", DEFAULT_BLANK_PAGE_HEIGHT))
            if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
                raise ValueError("dimensões de página inválidas")

            raw_bg = data.get("background")
            bg = str(raw_bg) if isinstance(raw_bg, str) and raw_bg in BACKGROUNDS else None
            bg_color = None if page_type == PAGE_TYPE_PDF else normalize_background_color(data.get("background_color"))
            raw_spacing = data.get("grid_spacing")
            grid_spacing = (
                None
                if (page_type == PAGE_TYPE_PDF or raw_spacing is None)
                else normalize_grid_spacing(raw_spacing)
            )

            raw_strokes = data.get("strokes", data.get("tracos", []))
            if not isinstance(raw_strokes, list):
                raise ValueError("lista de traços da página inválida")
            raw_images = data.get("images", data.get("imagens", []))
            if not isinstance(raw_images, list):
                raise ValueError("lista de imagens da página inválida")
            raw_tapes = data.get("tapes", [])
            if not isinstance(raw_tapes, list):
                raise ValueError("lista de fitas da página inválida")

            return cls(
                page_id=page_id,
                type=page_type,
                pdf_path=pdf_path,
                pdf_page_index=pdf_page_index,
                width=width,
                height=height,
                background=bg,
                background_color=bg_color,
                grid_spacing=grid_spacing,
                strokes=[Stroke.from_dict(item) for item in raw_strokes],
                images=[DrawingImage.from_dict(item) for item in raw_images],
                tapes=[OcclusionTape.from_dict(item) for item in raw_tapes],
            )
        except DrawingFormatError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise DrawingFormatError(f"Página inválida: {exc}") from exc


@dataclass
class Drawing:
    strokes: list[Stroke] = field(default_factory=list)
    background: str = DEFAULT_BACKGROUND
    images: list[DrawingImage] = field(default_factory=list)
    pages: list[DrawingPage] = field(default_factory=list)
    background_color: str | None = None
    mode: str = MODE_PAGED
    grid_spacing: int = DEFAULT_GRID_SPACING
    # Nº de páginas do e-book reflowable (.epub/.fb2) quando o caderno foi criado; None nos demais
    source_page_count: int | None = None
    tapes: list[OcclusionTape] = field(default_factory=list)


def normalize_source_page_count(value: object) -> int | None:
    """Valida `source_page_count` (inteiro positivo); qualquer outro valor vira None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def dumps_document(
    strokes: list[Stroke] | None = None,
    background: str = DEFAULT_BACKGROUND,
    images: list[DrawingImage] | None = None,
    pages: list[DrawingPage] | None = None,
    background_color: str | None = None,
    mode: str = MODE_PAGED,
    base_dir: PurePath | None = None,
    page_stroke_dicts: list[tuple[dict, ...]] | tuple[tuple[dict, ...], ...] | None = None,
    grid_spacing: int = DEFAULT_GRID_SPACING,
    source_page_count: int | None = None,
    tapes: list[OcclusionTape] | None = None,
) -> str:
    bg = background if background in BACKGROUNDS else DEFAULT_BACKGROUND
    bg_color = normalize_background_color(background_color)
    doc_mode = mode if mode in DRAWING_MODES else MODE_PAGED
    spacing = normalize_grid_spacing(grid_spacing)
    if pages is not None and len(pages) > 0:
        page_list = list(pages)
    else:
        st_list = list(strokes or [])
        im_list = list(images or [])
        tp_list = list(tapes or [])
        page_list = [
            DrawingPage(
                page_id="page-1",
                type=PAGE_TYPE_BLANK,
                width=PAGE_WIDTH,
                height=_page_required_height(st_list, im_list, tp_list),
                background_color=bg_color,
                strokes=st_list,
                images=im_list,
                tapes=tp_list,
            )
        ]

    if page_stroke_dicts is not None and len(page_stroke_dicts) == len(page_list):
        serialized_pages = [
            p.to_dict(base_dir=base_dir, stroke_dicts=s_dicts)
            for p, s_dicts in zip(page_list, page_stroke_dicts)
        ]
    else:
        serialized_pages = [p.to_dict(base_dir=base_dir) for p in page_list]

    doc: dict = {
        "formato": FORMAT_NAME,
        "versao": FORMAT_VERSION,
        "fundo": bg,
        "grid_spacing": spacing,
        "pages": serialized_pages,
    }
    if bg_color is not None:
        doc["background_color"] = bg_color
    if doc_mode == MODE_INFINITE:
        doc["mode"] = MODE_INFINITE
    source_count = normalize_source_page_count(source_page_count)
    if source_count is not None:
        doc["source_page_count"] = source_count
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def loads_document(text: str) -> Drawing:
    """Interpreta o conteúdo de um .taedraw (v2 multipágina ou v1 legado com migração automática)."""
    if not text.strip():
        return Drawing(pages=[DrawingPage(page_id="page-1", type=PAGE_TYPE_BLANK)])
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise DrawingFormatError(f"JSON inválido: {exc}") from exc
    if not isinstance(doc, dict) or doc.get("formato") != FORMAT_NAME:
        raise DrawingFormatError("O arquivo não é um desenho do Kuro Notes.")

    background = doc.get("fundo", DEFAULT_BACKGROUND)
    if background not in BACKGROUNDS:
        background = DEFAULT_BACKGROUND
    background_color = normalize_background_color(doc.get("background_color"))
    grid_spacing = normalize_grid_spacing(doc.get("grid_spacing"), fallback=DEFAULT_GRID_SPACING)
    raw_mode = doc.get("mode", MODE_PAGED)
    doc_mode = raw_mode if raw_mode in DRAWING_MODES else MODE_PAGED

    if "pages" in doc:
        raw_pages = doc["pages"]
        if not isinstance(raw_pages, list):
            raise DrawingFormatError("Lista de páginas inválida.")
        pages = [DrawingPage.from_dict(p) for p in raw_pages]
        if not pages:
            pages = [DrawingPage(page_id="page-1", type=PAGE_TYPE_BLANK, background_color=background_color)]
        # Modo infinito só é válido com página única em branco (sem PDF vinculado)
        if doc_mode == MODE_INFINITE and (len(pages) != 1 or pages[0].type == PAGE_TYPE_PDF):
            doc_mode = MODE_PAGED
        all_strokes = [s for p in pages for s in p.strokes]
        all_images = [img for p in pages for img in p.images]
        all_tapes = [t for p in pages for t in p.tapes]
        return Drawing(
            strokes=all_strokes,
            background=background,
            images=all_images,
            pages=pages,
            background_color=background_color,
            mode=doc_mode,
            grid_spacing=grid_spacing,
            source_page_count=normalize_source_page_count(doc.get("source_page_count")),
            tapes=all_tapes,
        )

    # Migração automática do formato legado v1 (página única com "tracos" e "imagens")
    raw = doc.get("tracos", [])
    if not isinstance(raw, list):
        raise DrawingFormatError("Lista de traços inválida.")
    raw_images = doc.get("imagens", [])
    if not isinstance(raw_images, list):
        raise DrawingFormatError("Lista de imagens inválida.")
    strokes = [Stroke.from_dict(item) for item in raw]
    images = [DrawingImage.from_dict(item) for item in raw_images]
    migrated = DrawingPage(
        page_id="page-1",
        type=PAGE_TYPE_BLANK,
        width=PAGE_WIDTH,
        height=_page_required_height(strokes, images),
        background_color=background_color,
        strokes=strokes,
        images=images,
    )
    return Drawing(
        strokes=strokes,
        background=background,
        images=images,
        pages=[migrated],
        background_color=background_color,
        grid_spacing=grid_spacing,
        tapes=[],
    )


# --------------------------------------------------------------------------- #
# Configurações da caneta, curva de pressão e suavização                      #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PenSettings:
    """Preferências da ferramenta Caneta: espessura, pressão, estabilização, formas, rabisco e pincel."""

    espessura: float = DEFAULT_PEN_WIDTH
    sensibilidade_pressao: int = DEFAULT_PRESSURE_SENSITIVITY
    curva_gamma: int = DEFAULT_PRESSURE_CURVE
    suavizacao: int = DEFAULT_SMOOTHING
    ajuste_formas: bool = DEFAULT_SHAPE_SNAP
    riscar_apagar: bool = DEFAULT_SCRIBBLE_ERASE
    botao_borracha: bool = DEFAULT_SIDE_BUTTON_ERASER
    brush: str = DEFAULT_BRUSH_STYLE

    def clamped(self) -> "PenSettings":
        width = float(self.espessura)
        if not math.isfinite(width):
            width = DEFAULT_PEN_WIDTH
        width = round(min(PEN_WIDTH_MAX, max(PEN_WIDTH_MIN, width)), 2)

        sens = float(self.sensibilidade_pressao)
        sens_int = DEFAULT_PRESSURE_SENSITIVITY if not math.isfinite(sens) else max(0, min(100, int(round(sens))))

        curve = float(self.curva_gamma)
        curve_int = DEFAULT_PRESSURE_CURVE if not math.isfinite(curve) else max(-50, min(50, int(round(curve))))

        smooth = float(self.suavizacao)
        smooth_int = DEFAULT_SMOOTHING if not math.isfinite(smooth) else max(0, min(100, int(round(smooth))))

        return PenSettings(
            espessura=width,
            sensibilidade_pressao=sens_int,
            curva_gamma=curve_int,
            suavizacao=smooth_int,
            ajuste_formas=bool(self.ajuste_formas),
            riscar_apagar=bool(self.riscar_apagar),
            botao_borracha=bool(self.botao_borracha),
            brush=normalize_brush_style(self.brush),
        )

    def to_dict(self) -> dict[str, float | int | bool | str]:
        c = self.clamped()
        data: dict[str, float | int | bool | str] = {
            "espessura": c.espessura,
            "sensibilidade_pressao": c.sensibilidade_pressao,
            "curva_gamma": c.curva_gamma,
            "suavizacao": c.suavizacao,
            "ajuste_formas": c.ajuste_formas,
            "riscar_apagar": c.riscar_apagar,
            "botao_borracha": c.botao_borracha,
        }
        if c.brush != DEFAULT_BRUSH_STYLE:
            data["brush"] = c.brush
        return data

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: object) -> "PenSettings":
        if not isinstance(data, dict):
            return cls()
        defaults = cls()

        def _num(key: str, fallback: float) -> float:
            val = data.get(key, fallback)
            try:
                f = float(val)
            except (TypeError, ValueError):
                return fallback
            return f if math.isfinite(f) else fallback

        raw_snap = data.get("ajuste_formas", defaults.ajuste_formas)
        snap = raw_snap if isinstance(raw_snap, bool) else defaults.ajuste_formas
        raw_scribble = data.get("riscar_apagar", defaults.riscar_apagar)
        scribble = raw_scribble if isinstance(raw_scribble, bool) else defaults.riscar_apagar
        raw_side_btn = data.get("botao_borracha", defaults.botao_borracha)
        side_btn = raw_side_btn if isinstance(raw_side_btn, bool) else defaults.botao_borracha
        brush = normalize_brush_style(data.get("brush", defaults.brush))

        return cls(
            espessura=_num("espessura", defaults.espessura),
            sensibilidade_pressao=int(round(_num("sensibilidade_pressao", defaults.sensibilidade_pressao))),
            curva_gamma=int(round(_num("curva_gamma", defaults.curva_gamma))),
            suavizacao=int(round(_num("suavizacao", defaults.suavizacao))),
            ajuste_formas=snap,
            riscar_apagar=scribble,
            botao_borracha=side_btn,
            brush=brush,
        ).clamped()

    @classmethod
    def from_json(cls, raw: str) -> "PenSettings":
        if not raw or not raw.strip():
            return cls()
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return cls()
        return cls.from_dict(parsed)


SOFT_PRESSURE_CONTACT_FLOOR = 0.42  # piso efetivo em curva macia (-50): largura mínima ~0.51 da nominal


def _soft_pressure_floor(curva_gamma: float) -> float:
    """Piso mínimo de pressão efetiva quando `curva_gamma < 0` (curva macia); 0.0 para neutra/firme."""
    clamped = max(-50.0, min(50.0, float(curva_gamma)))
    if clamped >= 0.0:
        return 0.0
    return SOFT_PRESSURE_CONTACT_FLOOR * (-clamped / 50.0)


def gamma_from_curve(curva_gamma: float) -> float:
    """Converte dureza [-50, +50] no expoente gamma de p^gamma.

    -50 (mais macia) -> gamma = 0.125 (curva côncava responsiva para toques leves)
      0 (neutra)     -> gamma = 1.00  (resposta linear)
    +50 (mais firme) -> gamma ≈ 2.83  (exige mais pressão para engrossar o traço)
    """
    clamped = max(-50.0, min(50.0, float(curva_gamma)))
    if clamped < 0.0:
        return 2.0 ** (clamped / (50.0 / 3.0))
    return 2.0 ** (clamped / (50.0 / 1.5))


def apply_pressure_curve(raw_pressure: float, sensitivity: float, curva_gamma: float) -> float:
    """Calcula a pressão efetiva em [0, 1] após curva p^gamma e sensibilidade [0, 100].

    Com sensibilidade 0%, retorna sempre 1.0 (traço uniforme estilo monoline).
    Com sensibilidade 100%, retorna p^gamma; quando `curva_gamma < 0` ("Macia"), aplica piso mínimo
    de contato e curva côncava mais responsiva, preservando intactas as curvas Neutra (0) e Firme (> 0).
    """
    p = max(0.0, min(1.0, float(raw_pressure)))
    s = max(0.0, min(100.0, float(sensitivity))) / 100.0
    if s <= 0.0:
        return 1.0
    gamma = gamma_from_curve(curva_gamma)
    if p <= 0.0:
        curved = 0.0
    else:
        floor = _soft_pressure_floor(curva_gamma)
        curved = floor + (1.0 - floor) * (p ** gamma)
    return (1.0 - s) + s * curved


def segment_width_for_pressure(base_width: float, effective_pressure: float, highlighter: bool = False) -> float:
    """Converte a pressão efetiva [0, 1] na largura final do segmento."""
    if highlighter:
        return base_width
    p = max(0.0, min(1.0, float(effective_pressure)))
    return base_width * (MIN_PRESSURE_WIDTH_RATIO + (1.0 - MIN_PRESSURE_WIDTH_RATIO) * p)


VELOCITY_THIN_LOW_SPEED = 140.0            # px/s abaixo do qual não há afinamento por velocidade
VELOCITY_THIN_HIGH_SPEED = 1800.0          # px/s em que o afinamento atinge o limite suave
VELOCITY_MAX_ATTENUATION = 0.22            # afinamento sutil (~22%) combinado com pressão real
VELOCITY_FALLBACK_MAX_ATTENUATION = 0.44   # variação orgânica quando o driver reporta 1.0 ou 0.0 fixo
VELOCITY_FALLBACK_BASE_PRESSURE = 0.88     # base confortável em fallback (evita fio invisível com 0.0)


def velocity_attenuation(
    speed: float,
    sensitivity: float,
    max_attenuation: float = VELOCITY_MAX_ATTENUATION,
) -> float:
    """Retorna o fator multiplicativo em [1 - max_attenuation, 1.0] para afinamento suave em curvas/pontas rápidas."""
    s = max(0.0, min(100.0, float(sensitivity))) / 100.0
    if s <= 0.0 or max_attenuation <= 0.0:
        return 1.0
    v = max(0.0, float(speed))
    if v <= VELOCITY_THIN_LOW_SPEED:
        return 1.0
    span = max(VELOCITY_THIN_HIGH_SPEED - VELOCITY_THIN_LOW_SPEED, 1.0)
    t = min(1.0, (v - VELOCITY_THIN_LOW_SPEED) / span)
    eased = t * t * (3.0 - 2.0 * t)
    return 1.0 - max_attenuation * s * eased


class StrokeWidthModulator:
    """Modula espessura combinando curva de pressão da caneta com afinamento sutil por velocidade.

    Quando o driver no Windows (ou mouse) reporta pressão constante `1.0` ou `0.0`, aplica fallback
    suave baseado na velocidade do traço (estilo caneta-tinteiro/esferográfica) sem degraus abruptos.
    """

    __slots__ = (
        "sensitivity",
        "curva_gamma",
        "highlighter",
        "_has_real_pressure",
        "_last_x",
        "_last_y",
        "_last_t",
        "_smooth_speed",
        "_smooth_pressure",
        "_sample_count",
    )

    def __init__(
        self,
        *,
        sensitivity: float = DEFAULT_PRESSURE_SENSITIVITY,
        curva_gamma: float = DEFAULT_PRESSURE_CURVE,
        highlighter: bool = False,
    ) -> None:
        self.sensitivity = max(0.0, min(100.0, float(sensitivity)))
        self.curva_gamma = max(-50.0, min(50.0, float(curva_gamma)))
        self.highlighter = bool(highlighter)
        self._has_real_pressure = False
        self._last_x: float | None = None
        self._last_y: float | None = None
        self._last_t: float | None = None
        self._smooth_speed = 0.0
        self._smooth_pressure: float | None = None
        self._sample_count = 0

    def reset(self) -> None:
        self._has_real_pressure = False
        self._last_x = None
        self._last_y = None
        self._last_t = None
        self._smooth_speed = 0.0
        self._smooth_pressure = None
        self._sample_count = 0

    @property
    def has_real_pressure(self) -> bool:
        return self._has_real_pressure

    @property
    def smooth_speed(self) -> float:
        return self._smooth_speed

    def update(self, x: float, y: float, raw_pressure: float, timestamp: float) -> float:
        """Retorna a pressão efetiva em [0, 1] combinando pressão física e atenuação por velocidade."""
        if self.highlighter or self.sensitivity <= 0.0:
            return 1.0

        fx = float(x)
        fy = float(y)
        ts = float(timestamp)
        raw_p = max(0.0, min(1.0, float(raw_pressure)))

        dt = 0.01
        if self._last_x is None or self._last_y is None or self._last_t is None:
            self._smooth_speed = 0.0
        else:
            dt = max(_ONE_EURO_MIN_DT, min(_ONE_EURO_MAX_DT, ts - self._last_t))
            inst_speed = math.hypot(fx - self._last_x, fy - self._last_y) / dt
            a_v = 1.0 - math.exp(-dt / 0.025)
            self._smooth_speed = a_v * inst_speed + (1.0 - a_v) * self._smooth_speed

        self._last_x = fx
        self._last_y = fy
        self._last_t = ts
        self._sample_count += 1

        if 0.0 < raw_p < 0.999:
            self._has_real_pressure = True

        if self._has_real_pressure:
            p_curve = apply_pressure_curve(raw_p, self.sensitivity, self.curva_gamma)
            vel_factor = velocity_attenuation(self._smooth_speed, self.sensitivity, VELOCITY_MAX_ATTENUATION)
            target = p_curve * vel_factor
            if raw_p > 0.0 and self.curva_gamma < 0.0:
                s = self.sensitivity / 100.0
                min_eff = (1.0 - s) + s * _soft_pressure_floor(self.curva_gamma)
                target = max(min_eff, target)
        else:
            base_p = apply_pressure_curve(VELOCITY_FALLBACK_BASE_PRESSURE, self.sensitivity, self.curva_gamma)
            entry_factor = (1.0 - 0.14 * (self.sensitivity / 100.0)) if self._sample_count == 1 else 1.0
            vel_factor = velocity_attenuation(
                self._smooth_speed,
                self.sensitivity,
                VELOCITY_FALLBACK_MAX_ATTENUATION,
            )
            target = base_p * entry_factor * vel_factor

        if self._smooth_pressure is None:
            self._smooth_pressure = target
        else:
            a_p = 1.0 - math.exp(-dt / 0.012)
            self._smooth_pressure = a_p * target + (1.0 - a_p) * self._smooth_pressure

        return max(0.0, min(1.0, self._smooth_pressure))


def ema_alpha(smoothing: float) -> float:
    """Retorna o fator alpha do filtro EMA em [0.20, 1.0] conforme estabilização [0, 100]."""
    s = max(0.0, min(100.0, float(smoothing))) / 100.0
    return 1.0 - 0.80 * s


def ema_step(
    prev_x: float,
    prev_y: float,
    raw_x: float,
    raw_y: float,
    smoothing: float,
) -> tuple[float, float]:
    """Aplica um passo do filtro exponencial de média móvel (EMA) nas coordenadas (x, y)."""
    alpha = ema_alpha(smoothing)
    if alpha >= 1.0 - 1e-9:
        return raw_x, raw_y
    inv = 1.0 - alpha
    return alpha * raw_x + inv * prev_x, alpha * raw_y + inv * prev_y


_ONE_EURO_MIN_DT = 0.003   # suporta digitalizadores de até ~333 Hz (200/240/266 Hz no Windows)
_ONE_EURO_MAX_DT = 0.25
ONE_EURO_DEFAULT_MIN_CUTOFF = 1.65
ONE_EURO_DEFAULT_BETA = 0.062


def _one_euro_alpha(cutoff: float, dt: float) -> float:
    tau = 1.0 / (2.0 * math.pi * max(cutoff, 1e-6))
    return 1.0 / (1.0 + tau / max(dt, 1e-6))


class OneEuroFilter1D:
    """Filtro 1€ (Casiez et al., CHI 2012) para suavização adaptativa à velocidade com baixo atraso."""

    __slots__ = ("min_cutoff", "beta", "d_cutoff", "_x_prev", "_dx_prev", "_t_prev", "_has_deriv")

    def __init__(
        self,
        min_cutoff: float = ONE_EURO_DEFAULT_MIN_CUTOFF,
        beta: float = ONE_EURO_DEFAULT_BETA,
        d_cutoff: float = 1.0,
    ) -> None:
        self.min_cutoff = max(0.05, float(min_cutoff))
        self.beta = max(0.0, float(beta))
        self.d_cutoff = max(0.05, float(d_cutoff))
        self._x_prev: float | None = None
        self._dx_prev = 0.0
        self._t_prev: float | None = None
        self._has_deriv = False

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = 0.0
        self._t_prev = None
        self._has_deriv = False

    def filter(self, value: float, timestamp: float) -> float:
        if self._x_prev is None or self._t_prev is None:
            self._x_prev = float(value)
            self._dx_prev = 0.0
            self._t_prev = float(timestamp)
            self._has_deriv = False
            return self._x_prev

        dt = max(_ONE_EURO_MIN_DT, min(_ONE_EURO_MAX_DT, float(timestamp) - self._t_prev))
        dx = (float(value) - self._x_prev) / dt
        if not self._has_deriv:
            edx = dx
            self._has_deriv = True
        else:
            a_d = _one_euro_alpha(self.d_cutoff, dt)
            edx = a_d * dx + (1.0 - a_d) * self._dx_prev
        cutoff = self.min_cutoff + self.beta * abs(edx)
        a = _one_euro_alpha(cutoff, dt)
        filtered = a * float(value) + (1.0 - a) * self._x_prev

        self._x_prev = filtered
        self._dx_prev = edx
        self._t_prev = float(timestamp)
        return filtered


class OneEuroStrokeFilter:
    """Filtro 1€ 2D isotrópico para coordenadas (x, y) com suavização leve de pressão em 100–300Hz+."""

    __slots__ = (
        "enabled",
        "min_cutoff",
        "beta",
        "d_cutoff",
        "_x_prev",
        "_y_prev",
        "_vx_prev",
        "_vy_prev",
        "_t_prev",
        "_has_deriv",
        "_p_filter",
    )

    def __init__(
        self,
        *,
        enabled: bool = True,
        min_cutoff: float = ONE_EURO_DEFAULT_MIN_CUTOFF,
        beta: float = ONE_EURO_DEFAULT_BETA,
        d_cutoff: float = 1.0,
        pressure_min_cutoff: float = 5.0,
        pressure_beta: float = 1.0,
    ) -> None:
        self.enabled = bool(enabled)
        self.min_cutoff = max(0.05, float(min_cutoff))
        self.beta = max(0.0, float(beta))
        self.d_cutoff = max(0.05, float(d_cutoff))
        self._x_prev: float | None = None
        self._y_prev: float | None = None
        self._vx_prev = 0.0
        self._vy_prev = 0.0
        self._t_prev: float | None = None
        self._has_deriv = False
        self._p_filter = OneEuroFilter1D(
            min_cutoff=pressure_min_cutoff,
            beta=pressure_beta,
            d_cutoff=1.0,
        )

    @classmethod
    def from_smoothing(cls, smoothing: float) -> "OneEuroStrokeFilter":
        """Constrói um filtro 1€ calibrado para o nível de estabilização [0, 100].

        Calibrado para digitalizadores no Windows (120–266 Hz): `min_cutoff` mais baixo
        elimina micro-tremores em traços lentos/diagonais, enquanto `beta` responsivo
        mantém a ponta do traço colada à caneta em movimentos rápidos sem lag perceptível.
        """
        s = max(0.0, min(100.0, float(smoothing))) / 100.0
        if s <= 0.0:
            return cls(enabled=False)
        # Lento: min_cutoff decai exponencialmente de ~2.6 Hz (suave) a ~0.44 Hz (firme)
        # Rápido: beta responsivo (0.076 -> 0.020) abre o corte de imediato para evitar lag
        min_cutoff = 2.6 * (0.17 ** s)
        beta = 0.020 + 0.056 * (1.0 - s)
        p_cutoff = 5.5 - 2.5 * s
        return cls(
            enabled=True,
            min_cutoff=min_cutoff,
            beta=beta,
            d_cutoff=1.0,
            pressure_min_cutoff=p_cutoff,
            pressure_beta=1.0,
        )

    def reset(self) -> None:
        self._x_prev = None
        self._y_prev = None
        self._vx_prev = 0.0
        self._vy_prev = 0.0
        self._t_prev = None
        self._has_deriv = False
        self._p_filter.reset()

    def filter(
        self,
        x: float,
        y: float,
        pressure: float,
        timestamp: float,
    ) -> tuple[float, float, float]:
        if not self.enabled:
            return float(x), float(y), max(0.0, min(1.0, float(pressure)))

        if self._x_prev is None or self._y_prev is None or self._t_prev is None:
            self._x_prev = float(x)
            self._y_prev = float(y)
            self._vx_prev = 0.0
            self._vy_prev = 0.0
            self._t_prev = float(timestamp)
            self._has_deriv = False
            fp = self._p_filter.filter(pressure, timestamp)
            return self._x_prev, self._y_prev, max(0.0, min(1.0, fp))

        dt = max(_ONE_EURO_MIN_DT, min(_ONE_EURO_MAX_DT, float(timestamp) - self._t_prev))
        vx = (float(x) - self._x_prev) / dt
        vy = (float(y) - self._y_prev) / dt
        if not self._has_deriv:
            evx, evy = vx, vy
            self._has_deriv = True
        else:
            a_d = _one_euro_alpha(self.d_cutoff, dt)
            evx = a_d * vx + (1.0 - a_d) * self._vx_prev
            evy = a_d * vy + (1.0 - a_d) * self._vy_prev
        speed = math.hypot(evx, evy)

        cutoff = self.min_cutoff + self.beta * speed
        a = _one_euro_alpha(cutoff, dt)
        inv = 1.0 - a
        fx = a * float(x) + inv * self._x_prev
        fy = a * float(y) + inv * self._y_prev
        fp = self._p_filter.filter(pressure, timestamp)

        self._x_prev = fx
        self._y_prev = fy
        self._vx_prev = evx
        self._vy_prev = evy
        self._t_prev = float(timestamp)
        return fx, fy, max(0.0, min(1.0, fp))


def catmull_rom_smooth_points(
    points: list[tuple[float, float, float]],
    subdivisions: int = 3,
    alpha: float = 0.5,
) -> list[tuple[float, float, float]]:
    """Interpola a polilinha com spline Catmull-Rom centrípeta (sem loops/overshoot), preservando extremidades."""
    n = len(points)
    if n < 3 or subdivisions <= 1:
        return list(points)

    # Pontos fantasma refletidos nas extremidades para tangentes naturais
    p_start = (
        2.0 * points[0][0] - points[1][0],
        2.0 * points[0][1] - points[1][1],
        points[0][2],
    )
    p_end = (
        2.0 * points[-1][0] - points[-2][0],
        2.0 * points[-1][1] - points[-2][1],
        points[-1][2],
    )
    ext = [p_start, *points, p_end]

    def _knot_delta(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        return max(d ** alpha, 1e-4)

    out: list[tuple[float, float, float]] = [points[0]]
    for i in range(n - 1):
        p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
        t0 = 0.0
        t1 = t0 + _knot_delta(p0, p1)
        t2 = t1 + _knot_delta(p1, p2)
        t3 = t2 + _knot_delta(p2, p3)
        dt12 = t2 - t1
        dt01 = t1 - t0
        dt23 = t3 - t2
        dt02 = t2 - t0
        dt13 = t3 - t1

        for step in range(1, subdivisions):
            t = t1 + (dt12 * step) / subdivisions
            a1x = (t1 - t) / dt01 * p0[0] + (t - t0) / dt01 * p1[0]
            a1y = (t1 - t) / dt01 * p0[1] + (t - t0) / dt01 * p1[1]
            a2x = (t2 - t) / dt12 * p1[0] + (t - t1) / dt12 * p2[0]
            a2y = (t2 - t) / dt12 * p1[1] + (t - t1) / dt12 * p2[1]
            a3x = (t3 - t) / dt23 * p2[0] + (t - t2) / dt23 * p3[0]
            a3y = (t3 - t) / dt23 * p2[1] + (t - t2) / dt23 * p3[1]

            b1x = (t2 - t) / dt02 * a1x + (t - t0) / dt02 * a2x
            b1y = (t2 - t) / dt02 * a1y + (t - t0) / dt02 * a2y
            b2x = (t3 - t) / dt13 * a2x + (t - t1) / dt13 * a3x
            b2y = (t3 - t) / dt13 * a2y + (t - t1) / dt13 * a3y

            cx = (t2 - t) / dt12 * b1x + (t - t1) / dt12 * b2x
            cy = (t2 - t) / dt12 * b1y + (t - t1) / dt12 * b2y
            frac = step / subdivisions
            cp = p1[2] + frac * (p2[2] - p1[2])
            out.append((cx, cy, max(0.0, min(1.0, cp))))

        out.append(p2)

    return out


def chaikin_smooth_points(
    points: list[tuple[float, float, float]],
    iterations: int = 1,
    ratio: float = 0.25,
) -> list[tuple[float, float, float]]:
    """Suaviza uma polilinha (x, y, p) via corte de cantos de Chaikin preservando as extremidades."""
    if iterations <= 0 or len(points) < 3:
        return list(points)
    cut = max(0.0, min(0.5, float(ratio)))
    if cut <= 0.0:
        return list(points)
    inv = 1.0 - cut
    pts = list(points)
    for _ in range(iterations):
        if len(pts) < 3:
            break
        nxt: list[tuple[float, float, float]] = [pts[0]]
        for (x0, y0, p0), (x1, y1, p1) in zip(pts, pts[1:]):
            nxt.append((inv * x0 + cut * x1, inv * y0 + cut * y1, inv * p0 + cut * p1))
            nxt.append((cut * x0 + inv * x1, cut * y0 + inv * y1, cut * p0 + inv * p1))
        nxt.append(pts[-1])
        pts = nxt
    return pts


def smooth_stroke_points(
    points: list[tuple[float, float, float]],
    smoothing: float,
    min_distance: float = 0.35,
) -> list[tuple[float, float, float]]:
    """Aplica suavização pós-traço (Laplaciana + Catmull-Rom centrípeta) proporcional a `smoothing` [0, 100]."""
    s = max(0.0, min(100.0, float(smoothing))) / 100.0
    if s <= 0.0 or len(points) < 3:
        return list(points)

    pts = list(points)

    # 1. Suavização Laplaciana preservando extremidades (atenua tremores de alta frequência)
    lap_passes = 1 if s <= 0.35 else (2 if s <= 0.70 else 3)
    weight = 0.48 * s
    inv_w = 1.0 - weight
    for _ in range(lap_passes):
        nxt = [pts[0]]
        for i in range(1, len(pts) - 1):
            px, py, _ = pts[i - 1]
            cx, cy, cp = pts[i]
            nx, ny, _ = pts[i + 1]
            mx = 0.5 * (px + nx)
            my = 0.5 * (py + ny)
            nxt.append((inv_w * cx + weight * mx, inv_w * cy + weight * my, cp))
        nxt.append(pts[-1])
        pts = nxt

    # 2. Interpolação suave via Catmull-Rom centrípeta (elimina quinas poligonais sem overshoot)
    subdivisions = 2 if s <= 0.40 else 3
    pts = catmull_rom_smooth_points(pts, subdivisions=subdivisions, alpha=0.5)

    # 3. Compactação de pontos redundantes mantendo as extremidades exatas
    if min_distance > 0.0 and len(pts) > 2:
        min_d2 = min_distance * min_distance
        compacted = [pts[0]]
        for pt in pts[1:-1]:
            lx, ly, _ = compacted[-1]
            if (pt[0] - lx) ** 2 + (pt[1] - ly) ** 2 >= min_d2:
                compacted.append(pt)
        compacted.append(pts[-1])
        pts = compacted

    return pts

