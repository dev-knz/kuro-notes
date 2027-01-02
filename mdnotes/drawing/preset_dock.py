"""Dock lateral flutuante de presets rápidos de caneta e marca-texto no canvas."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons
from ..drawing_model import (
    COLOR_TOKENS,
    DEFAULT_COLOR,
    HIGHLIGHTER_ALPHA,
    PEN_WIDTH_MAX,
    PEN_WIDTH_MIN,
    is_dark_color,
    normalize_hex_color,
    resolve_color,
)
from ..theme import DARK, Palette

PEN_PRESETS_SETTINGS_KEY = "drawingPenPresets"
PEN_DOCK_COLLAPSED_KEY = "drawingPenDockCollapsed"
PEN_PRESET_TOOL_PEN = "pen"
PEN_PRESET_TOOL_HIGHLIGHTER = "highlighter"
VALID_PRESET_TOOLS: tuple[str, ...] = (PEN_PRESET_TOOL_PEN, PEN_PRESET_TOOL_HIGHLIGHTER)
PRESET_SLOT_COUNT = 5
HIGHLIGHTER_WIDTH_MIN = 4.0
HIGHLIGHTER_WIDTH_MAX = 40.0
PEN_DOCK_WIDTH = 44
PEN_DOCK_EXPANDED_HEIGHT = 220
PEN_DOCK_COLLAPSED_WIDTH = 18
PEN_DOCK_COLLAPSED_HEIGHT = 50
PEN_DOCK_BG_DARK = "#1E222B"
PEN_DOCK_BORDER_DARK = "#2E3340"
PEN_DOCK_BG_LIGHT = "#F4F2EC"
PEN_DOCK_BORDER_LIGHT = "#DCD9D0"
PEN_DOCK_BG = PEN_DOCK_BG_DARK
PEN_DOCK_BORDER = PEN_DOCK_BORDER_DARK


@dataclass(frozen=True)
class PenPreset:
    """Configuração de um slot rápido do dock lateral (caneta ou marca-texto)."""

    tool: str
    color: str
    width: float
    label: str = ""
    dark_color: str | None = None

    def resolved_color(self, *, dark_surface: bool) -> str:
        """Resolve a cor real (#rrggbb) do preset considerando a superfície do papel."""
        if self.color in COLOR_TOKENS:
            return resolve_color(self.color, dark=dark_surface)
        if dark_surface and self.dark_color:
            return self.dark_color
        return resolve_color(self.color, dark=dark_surface)

    def canvas_color_token(self, *, dark_surface: bool) -> str:
        """Retorna o token de cor a aplicar no canvas ('ink' preservado; senão hex resolvido)."""
        if self.color == DEFAULT_COLOR:
            return DEFAULT_COLOR
        return self.resolved_color(dark_surface=dark_surface)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "tool": self.tool,
            "color": self.color,
            "width": round(float(self.width), 2),
        }
        if self.label:
            data["label"] = self.label
        if self.dark_color:
            data["dark_color"] = self.dark_color
        return data


DEFAULT_PEN_PRESETS: tuple[PenPreset, ...] = (
    PenPreset(
        tool=PEN_PRESET_TOOL_PEN,
        color=DEFAULT_COLOR,
        width=1.8,
        label="Caneta fina primária",
    ),
    PenPreset(
        tool=PEN_PRESET_TOOL_PEN,
        color="#2563eb",
        dark_color="#60a5fa",
        width=2.4,
        label="Azul títulos",
    ),
    PenPreset(
        tool=PEN_PRESET_TOOL_PEN,
        color="#dc2626",
        dark_color="#f87171",
        width=2.2,
        label="Vermelho alertas",
    ),
    PenPreset(
        tool=PEN_PRESET_TOOL_PEN,
        color="#16a34a",
        dark_color="#4ade80",
        width=2.2,
        label="Verde exemplos",
    ),
    PenPreset(
        tool=PEN_PRESET_TOOL_HIGHLIGHTER,
        color="#facc15",
        width=14.0,
        label="Marca-texto amarelo",
    ),
)


def normalize_pen_preset(raw: object, fallback: PenPreset) -> PenPreset:
    """Valida e normaliza um dicionário de preset com fallback seguro."""
    if not isinstance(raw, dict):
        return fallback
    tool = raw.get("tool")
    if tool not in VALID_PRESET_TOOLS:
        tool = fallback.tool

    raw_color = raw.get("color")
    if isinstance(raw_color, str) and raw_color.strip() in COLOR_TOKENS:
        color = raw_color.strip()
    else:
        norm_hex = normalize_hex_color(raw_color)
        color = norm_hex if norm_hex is not None else fallback.color

    raw_dark = raw.get("dark_color")
    dark_color = normalize_hex_color(raw_dark) if raw_dark is not None else None

    raw_width = raw.get("width", fallback.width)
    try:
        w = float(raw_width)
    except (TypeError, ValueError):
        w = fallback.width
    if not math.isfinite(w):
        w = fallback.width
    if tool == PEN_PRESET_TOOL_HIGHLIGHTER:
        w = max(HIGHLIGHTER_WIDTH_MIN, min(HIGHLIGHTER_WIDTH_MAX, w))
    else:
        w = max(PEN_WIDTH_MIN, min(PEN_WIDTH_MAX, w))

    raw_label = raw.get("label")
    label = str(raw_label).strip() if isinstance(raw_label, str) else ""
    return PenPreset(
        tool=tool,
        color=color,
        width=round(w, 2),
        label=label,
        dark_color=dark_color,
    )


def loads_pen_presets(raw: str | None) -> list[PenPreset]:
    """Desserializa os 5 presets do dock salvos em QSettings com fallback seguro."""
    defaults = list(DEFAULT_PEN_PRESETS)
    if not raw or not isinstance(raw, str):
        return defaults
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return defaults
    if not isinstance(parsed, list):
        return defaults
    result: list[PenPreset] = []
    for idx, fallback in enumerate(defaults):
        item = parsed[idx] if idx < len(parsed) else None
        result.append(normalize_pen_preset(item, fallback))
    return result


def dumps_pen_presets(presets: list[PenPreset] | tuple[PenPreset, ...]) -> str:
    """Serializa a lista de presets do dock em JSON compacto para QSettings."""
    items = [p.to_dict() for p in list(presets)[:PRESET_SLOT_COUNT]]
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))


def _preset_slot_icon(
    preset: PenPreset,
    *,
    dark_surface: bool,
    border_hex: str = PEN_DOCK_BORDER,
    dark_theme: bool = True,
    size: int = 28,
) -> QIcon:
    """Desenha ícone vetorial de ponta de caneta ou marca-texto adaptado ao tema ativo do dock."""
    _ = border_hex
    app = QGuiApplication.instance()
    ratio = max(2.0, app.devicePixelRatio() if app else 1.0)
    pm = QPixmap(QSize(round(size * ratio), round(size * ratio)))
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(ratio)

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 28.0
    painter.scale(scale, scale)

    resolved_hex = preset.resolved_color(dark_surface=dark_surface)
    color = QColor(resolved_hex)
    dark_ink = is_dark_color(resolved_hex)

    if dark_theme:
        # Corpo em grafite frio contrastando com o fundo azul-ardósia do dock
        body_fill = QColor("#303644")
        cone_fill = QColor("#434B5D")
        outline = QColor("#586278")
        nib_outline = QColor(255, 255, 255, 130) if dark_ink else QColor(255, 255, 255, 60)
    else:
        # Corpo claro com contorno nítido sobre a superfície clara (#F4F2EC) do dock
        body_fill = QColor("#FFFFFF")
        cone_fill = QColor("#E7E4DC")
        outline = QColor("#8F8B82")
        nib_outline = QColor(20, 20, 18, 120) if dark_ink else QColor(38, 37, 33, 95)

    cy = 11.4

    if preset.tool == PEN_PRESET_TOOL_HIGHLIGHTER:
        w_ratio = max(
            0.0,
            min(
                1.0,
                (preset.width - HIGHLIGHTER_WIDTH_MIN)
                / (HIGHLIGHTER_WIDTH_MAX - HIGHLIGHTER_WIDTH_MIN),
            ),
        )

        # Corpo largo do marca-texto
        body_rect = QRectF(1.2, cy - 5.2, 13.0, 10.4)
        painter.setPen(QPen(outline, 0.95))
        painter.setBrush(body_fill)
        painter.drawRoundedRect(body_rect, 2.4, 2.4)

        # Faixa larga colorida no corpo
        painter.setPen(QPen(nib_outline, 0.5) if dark_ink else Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRect(QRectF(4.6, cy - 4.7, 6.4, 9.4))

        # Colarinho chanfrado
        collar = QPainterPath()
        collar.moveTo(14.0, cy - 4.7)
        collar.lineTo(18.4, cy - 3.3)
        collar.lineTo(18.4, cy + 3.3)
        collar.lineTo(14.0, cy + 4.7)
        collar.closeSubpath()
        painter.setPen(QPen(outline, 0.9))
        painter.setBrush(cone_fill)
        painter.drawPath(collar)

        # Ponta chanfrada (chisel tip) na cor do preset, variando altura com a espessura
        half_h = 2.5 + w_ratio * 1.5
        tip = QPainterPath()
        tip.moveTo(18.4, cy - half_h)
        tip.lineTo(22.5, cy - half_h)
        tip.lineTo(25.8, cy + half_h * 0.45)
        tip.lineTo(25.8, cy + half_h)
        tip.lineTo(18.4, cy + half_h)
        tip.closeSubpath()
        painter.setPen(QPen(nib_outline, 0.65))
        painter.setBrush(color)
        painter.drawPath(tip)

        # Faixa translúcida indicadora de largura do destaque
        hl_fill = QColor(color)
        hl_fill.setAlpha(max(145, HIGHLIGHTER_ALPHA + 55))
        bar_w = 11.5 + w_ratio * 6.0
        bar_h = 2.8 + w_ratio * 1.8
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(hl_fill)
        painter.drawRoundedRect(
            QRectF(14.0 - bar_w / 2.0, 22.6 - bar_h / 2.0, bar_w, bar_h),
            1.4,
            1.4,
        )
    else:
        w_ratio = max(0.0, min(1.0, (preset.width - 0.8) / 5.2))

        # Corpo cilíndrico da caneta
        body_rect = QRectF(1.4, cy - 3.9, 12.8, 7.8)
        painter.setPen(QPen(outline, 0.95))
        painter.setBrush(body_fill)
        painter.drawRoundedRect(body_rect, 2.2, 2.2)

        # Faixa colorida no corpo da caneta
        painter.setPen(QPen(nib_outline, 0.5) if dark_ink else Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRect(QRectF(5.8, cy - 3.4, 4.6, 6.8))

        # Bico cônico afinando para a ponta
        cone = QPainterPath()
        cone.moveTo(14.0, cy - 3.6)
        cone.lineTo(20.2, cy - 1.55)
        cone.lineTo(20.2, cy + 1.55)
        cone.lineTo(14.0, cy + 3.6)
        cone.closeSubpath()
        painter.setPen(QPen(outline, 0.9))
        painter.setBrush(cone_fill)
        painter.drawPath(cone)

        # Ponta (nib) na cor do preset, com largura proporcional à espessura
        nib_base = 1.35 + w_ratio * 1.0
        tip_r = 0.6 + w_ratio * 0.75
        tip_x = 25.2
        nib = QPainterPath()
        nib.moveTo(20.0, cy - nib_base)
        nib.lineTo(tip_x - tip_r * 0.5, cy - tip_r * 0.85)
        nib.quadTo(tip_x + 0.4, cy, tip_x - tip_r * 0.5, cy + tip_r * 0.85)
        nib.lineTo(20.0, cy + nib_base)
        nib.closeSubpath()
        painter.setPen(QPen(nib_outline, 0.65))
        painter.setBrush(color)
        painter.drawPath(nib)

        # Traço indicador inferior refletindo cor e espessura configurada
        stroke_w = 1.25 + w_ratio * 2.2
        line_w = 8.5 + w_ratio * 7.0
        if dark_theme:
            indicator_color = QColor("#d4d8e2") if dark_ink else color
        else:
            indicator_color = QColor("#57544C") if color.lightness() > 215 else color
        pen_bar = QPen(indicator_color, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_bar)
        painter.drawLine(
            QPointF(14.0 - line_w / 2.0, 22.6),
            QPointF(14.0 + line_w / 2.0, 22.6),
        )

    painter.end()
    return QIcon(pm)


class PenPresetDock(QFrame):
    """Pílula lateral vertical flutuante estilo StarNotes com 5 presets rápidos e recolhimento."""

    presetSelected = Signal(int)
    savePresetRequested = Signal(int)
    resetPresetRequested = Signal(int)
    collapsedChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PenPresetDock")
        self.setProperty("collapsed", False)
        self.setFixedSize(PEN_DOCK_WIDTH, PEN_DOCK_EXPANDED_HEIGHT)
        self._presets: list[PenPreset] = list(DEFAULT_PEN_PRESETS)
        self._active_index: int | None = None
        self._collapsed: bool = False
        self._dark_surface: bool = False
        self._palette: Palette | None = None

        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(3, 8, 3, 6)
        self._root_layout.setSpacing(3)

        self._slots_container = QWidget(self)
        self._slots_container.setObjectName("PenPresetSlotsContainer")
        slots_layout = QVBoxLayout(self._slots_container)
        slots_layout.setContentsMargins(0, 0, 0, 0)
        slots_layout.setSpacing(4)

        self.slot_buttons: list[QToolButton] = []
        self._slot_group = QButtonGroup(self)
        self._slot_group.setExclusive(False)
        for idx in range(PRESET_SLOT_COUNT):
            btn = QToolButton(self._slots_container)
            btn.setObjectName("PenPresetSlotBtn")
            btn.setAutoRaise(True)
            btn.setCheckable(True)
            btn.setFixedSize(38, 34)
            btn.setIconSize(QSize(28, 28))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.clicked.connect(lambda _=False, i=idx: self._on_slot_clicked(i))
            btn.customContextMenuRequested.connect(
                lambda pos, i=idx, b=btn: self._open_slot_context_menu(i, b.mapToGlobal(pos))
            )
            self._slot_group.addButton(btn, idx)
            self.slot_buttons.append(btn)
            slots_layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self._root_layout.addWidget(self._slots_container)

        self.collapse_btn = QToolButton(self)
        self.collapse_btn.setObjectName("PenPresetCollapseBtn")
        self.collapse_btn.setAutoRaise(True)
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.collapse_btn.clicked.connect(self.toggle_collapsed)
        self._root_layout.addWidget(self.collapse_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        self._refresh_buttons()
        self._sync_collapsed_appearance()

    @property
    def presets(self) -> list[PenPreset]:
        return list(self._presets)

    @property
    def active_index(self) -> int | None:
        return self._active_index

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_presets(self, presets: list[PenPreset]) -> None:
        if len(presets) == PRESET_SLOT_COUNT:
            self._presets = list(presets)
            self._refresh_buttons()

    def set_active_index(self, index: int | None) -> None:
        if index is not None and not (0 <= index < len(self.slot_buttons)):
            index = None
        self._active_index = index
        for idx, btn in enumerate(self.slot_buttons):
            btn.setChecked(idx == index)

    def set_dark_surface(self, dark_surface: bool) -> None:
        val = bool(dark_surface)
        if val != self._dark_surface:
            self._dark_surface = val
            self._refresh_buttons()

    def set_collapsed(self, collapsed: bool, *, emit: bool = True) -> None:
        val = bool(collapsed)
        changed = val != self._collapsed
        self._collapsed = val
        self._sync_collapsed_appearance()
        self.raise_()
        if changed and emit:
            self.collapsedChanged.emit(val)

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed, emit=True)

    def _is_dark_theme(self) -> bool:
        return self._palette is not None and self._palette.name == DARK

    def _sync_collapsed_appearance(self) -> None:
        self._slots_container.setVisible(not self._collapsed)
        self.setProperty("collapsed", self._collapsed)
        dark_theme = self._is_dark_theme()
        if self._collapsed:
            self.setFixedSize(PEN_DOCK_COLLAPSED_WIDTH, PEN_DOCK_COLLAPSED_HEIGHT)
            self._root_layout.setContentsMargins(0, 0, 0, 0)
            self._root_layout.setSpacing(0)
            self.collapse_btn.setFixedSize(PEN_DOCK_COLLAPSED_WIDTH, PEN_DOCK_COLLAPSED_HEIGHT)
            self.collapse_btn.setIconSize(QSize(12, 12))
            chevron_color = (
                "#C5CCD8"
                if dark_theme
                else (self._palette.text_strong if self._palette is not None else "#37352F")
            )
            self.collapse_btn.setIcon(icons.icon("chevron_right", chevron_color, size=12, stroke=1.8))
            self.collapse_btn.setToolTip(i18n.tr("draw.preset_dock.expand_tooltip"))
        else:
            self.setFixedSize(PEN_DOCK_WIDTH, PEN_DOCK_EXPANDED_HEIGHT)
            self._root_layout.setContentsMargins(3, 8, 3, 6)
            self._root_layout.setSpacing(3)
            self.collapse_btn.setFixedSize(28, 14)
            self.collapse_btn.setIconSize(QSize(10, 10))
            chevron_color = (
                "#8B94A8"
                if dark_theme
                else (self._palette.muted if self._palette is not None else "#85837C")
            )
            self.collapse_btn.setIcon(icons.icon("chevron_left", chevron_color, size=10, stroke=1.8))
            self.collapse_btn.setToolTip(i18n.tr("draw.preset_dock.collapse_tooltip"))
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.update()

    def apply_theme(self, p: Palette) -> None:
        self._palette = p
        self._refresh_buttons()
        self._sync_collapsed_appearance()
        self.update()

    def retranslate_ui(self) -> None:
        self._refresh_buttons()
        self._sync_collapsed_appearance()

    def _slot_tooltip(self, idx: int, preset: PenPreset) -> str:
        kind = (
            i18n.tr("draw.preset_dock.kind_highlighter")
            if preset.tool == PEN_PRESET_TOOL_HIGHLIGHTER
            else i18n.tr("draw.preset_dock.kind_pen")
        )
        title = preset.label or f"Preset {idx + 1}"
        width_str = f"{preset.width:.1f}".rstrip("0").rstrip(".")
        if preset.color == DEFAULT_COLOR:
            color_desc = i18n.tr("draw.preset_dock.color_adaptive")
        else:
            color_desc = preset.resolved_color(dark_surface=self._dark_surface).upper()
        return i18n.tr(
            "draw.preset_dock.slot_tooltip",
            title=title,
            kind=kind,
            width=width_str,
            color=color_desc,
        )

    def _refresh_buttons(self) -> None:
        dark_theme = self._is_dark_theme()
        border_hex = PEN_DOCK_BORDER_DARK if dark_theme else PEN_DOCK_BORDER_LIGHT
        for idx, btn in enumerate(self.slot_buttons):
            preset = self._presets[idx]
            btn.setIcon(
                _preset_slot_icon(
                    preset,
                    dark_surface=self._dark_surface,
                    border_hex=border_hex,
                    dark_theme=dark_theme,
                    size=28,
                )
            )
            btn.setToolTip(self._slot_tooltip(idx, preset))
            btn.setChecked(idx == self._active_index)

    def _on_slot_clicked(self, index: int) -> None:
        self.set_active_index(index)
        self.presetSelected.emit(index)

    def _open_slot_context_menu(self, index: int, global_pos: QPoint) -> None:
        menu = QMenu(self)
        save_act = menu.addAction(i18n.tr("draw.preset_dock.save_slot", num=index + 1))
        reset_act = menu.addAction(i18n.tr("draw.preset_dock.reset_slot", num=index + 1))
        chosen = menu.exec(global_pos)
        if chosen is save_act:
            self.savePresetRequested.emit(index)
        elif chosen is reset_act:
            self.resetPresetRequested.emit(index)
