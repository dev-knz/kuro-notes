"""Widget leve e efêmero de rascunho manuscrito (scratchpad) para revisão de Flashcards."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPointingDevice,
    QTabletEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QFrame, QSizePolicy, QToolButton, QWidget

from . import i18n, icons
from .drawing_model import (
    OneEuroStrokeFilter,
    StrokeWidthModulator,
    segment_width_for_pressure,
)
from .theme import BLUE, LIGHT, PALETTES, Palette, is_dark_theme

TOOL_PEN = "pen"
TOOL_ERASER = "eraser"

COLOR_INK = "ink"
COLOR_ACCENT = "accent"
COLOR_WARM = "warm"
SCRATCHPAD_COLOR_KEYS: tuple[str, ...] = (COLOR_INK, COLOR_ACCENT, COLOR_WARM)

DEFAULT_PEN_WIDTH = 2.6
DEFAULT_ERASER_RADIUS = 12.0
DOT_GRID_SPACING = 22
MIN_ZOOM = 0.5
MAX_ZOOM = 3.0
ZOOM_STEP_FACTOR = 1.2
DEFAULT_MIN_HEIGHT = 140
EXPANDED_MIN_HEIGHT = 340
_MAX_UNDO_STEPS = 40
_MINIMAP_W = 176
_MINIMAP_H = 112
_MINIMAP_TOGGLE_SIZE = 26


def resolve_scratchpad_colors(palette: Palette) -> dict[str, str]:
    """Retorna as 3 cores rápidas da caneta harmonizadas nos 3 temas (Claro, Escuro, Azul-ardósia)."""
    if palette.name == BLUE:
        return {
            COLOR_INK: "#EDF3FC",
            COLOR_ACCENT: "#7CC0F8",
            COLOR_WARM: "#F09A84",
        }
    if is_dark_theme(palette):
        return {
            COLOR_INK: "#E6E9EF",
            COLOR_ACCENT: "#7EA8D8",
            COLOR_WARM: "#E08672",
        }
    return {
        COLOR_INK: "#26282E",
        COLOR_ACCENT: "#2B5B84",
        COLOR_WARM: "#B85A3A",
    }


def _point_to_segment_distance_sq(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    dx = bx - ax
    dy = by - ay
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-9:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return (px - proj_x) ** 2 + (py - proj_y) ** 2


@dataclass(frozen=True)
class ScratchPoint:
    x: float
    y: float
    width: float


@dataclass
class ScratchStroke:
    color_key: str
    points: list[ScratchPoint] = field(default_factory=list)


class FlashcardScratchpadMinimap(QFrame):
    """Minimapa recolhível flutuante no canto do FlashcardScratchpad com pan e botões +/-."""

    def __init__(self, pad: FlashcardScratchpad) -> None:
        super().__init__(pad)
        self._pad = pad
        self._dragging = False
        self._drag_mapping: tuple[float, float, float] | None = None
        self._drag_grab_offset = QPointF(0.0, 0.0)
        self.setObjectName("FlashcardsScratchMinimap")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(_MINIMAP_W, _MINIMAP_H)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self.zoom_in_btn = QToolButton(self)
        self.zoom_in_btn.setObjectName("FlashcardsScratchMinimapZoomBtn")
        self.zoom_in_btn.setFixedSize(20, 20)
        self.zoom_in_btn.setIconSize(QSize(11, 11))
        self.zoom_in_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_in_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_in_btn.clicked.connect(self._pad.zoom_in)
        self.zoom_in_btn.move(_MINIMAP_W - 26, 8)

        self.zoom_out_btn = QToolButton(self)
        self.zoom_out_btn.setObjectName("FlashcardsScratchMinimapZoomBtn")
        self.zoom_out_btn.setFixedSize(20, 20)
        self.zoom_out_btn.setIconSize(QSize(11, 11))
        self.zoom_out_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_out_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zoom_out_btn.clicked.connect(self._pad.zoom_out)
        self.zoom_out_btn.move(_MINIMAP_W - 26, 32)

        self.apply_theme(PALETTES[LIGHT])
        self.retranslate_ui()
        self.hide()

    def apply_theme(self, palette: Palette) -> None:
        self.zoom_in_btn.setIcon(icons.icon("plus", palette.muted, size=11))
        self.zoom_out_btn.setIcon(icons.icon("minus", palette.muted, size=11))
        self.update()

    def retranslate_ui(self) -> None:
        self.zoom_in_btn.setToolTip(i18n.tr("flashcards.scratchpad.zoom_in_tooltip"))
        self.zoom_out_btn.setToolTip(i18n.tr("flashcards.scratchpad.zoom_out_tooltip"))

    def _draw_rect(self) -> QRectF:
        return QRectF(8.0, 8.0, float(self.width() - 38), float(self.height() - 16))

    def _compute_mapping(self) -> tuple[QRectF, QRectF, QRectF, float, float, float]:
        """Retorna (sheet_rect, viewport_rect, world_rect, scale, ox, oy) sem realimentação do viewport."""
        pad_w = max(360.0, float(self._pad.width()))
        pad_h = max(220.0, float(self._pad.height()))
        sheet_rect = QRectF(0.0, 0.0, pad_w, pad_h)

        z = self._pad.zoom
        ox_pad, oy_pad = self._pad.offset
        vp_rect = QRectF(
            -ox_pad / z,
            -oy_pad / z,
            max(40.0, float(self._pad.width())) / z,
            max(40.0, float(self._pad.height())) / z,
        )

        # Regra de ouro: world depende APENAS de sheet_rect U strokes_bbox (nunca de vp_rect!)
        world = self._pad.logical_content_bounds()
        margin_x = max(80.0, world.width() * 0.22)
        margin_y = max(60.0, world.height() * 0.22)
        world = world.adjusted(-margin_x, -margin_y, margin_x, margin_y)

        draw = self._draw_rect()
        scale = min(
            draw.width() / max(1.0, world.width()),
            draw.height() / max(1.0, world.height()),
        )
        mapped_w = world.width() * scale
        mapped_h = world.height() * scale
        ox = draw.left() + (draw.width() - mapped_w) * 0.5 - world.left() * scale
        oy = draw.top() + (draw.height() - mapped_h) * 0.5 - world.top() * scale
        return sheet_rect, vp_rect, world, scale, ox, oy

    def viewport_rect_in_minimap(self) -> QRectF:
        """Retorna o retângulo do viewport atual projetado em coordenadas do minimapa."""
        _sheet, vp, _world, scale, ox, oy = self._compute_mapping()
        return QRectF(
            vp.left() * scale + ox,
            vp.top() * scale + oy,
            vp.width() * scale,
            vp.height() * scale,
        )

    def _begin_drag(self, pos: QPointF) -> None:
        # Ignora cliques sobre a área dos botões +/- à direita
        if not self._draw_rect().adjusted(-4.0, -4.0, 4.0, 4.0).contains(pos):
            return
        _sheet, vp, _world, scale, ox, oy = self._compute_mapping()
        if scale <= 1e-6:
            return
        self._dragging = True
        # Congela o mapeamento no início do arraste até o release
        self._drag_mapping = (scale, ox, oy)
        vp_m = QRectF(
            vp.left() * scale + ox,
            vp.top() * scale + oy,
            vp.width() * scale,
            vp.height() * scale,
        )
        if vp_m.contains(pos):
            # Preserva o ponto de agarre dentro do retângulo do viewport (sem pulo no clique)
            self._drag_grab_offset = QPointF(
                float(pos.x()) - vp_m.center().x(),
                float(pos.y()) - vp_m.center().y(),
            )
        else:
            # Clique fora do viewport centraliza imediatamente no ponto clicado
            self._drag_grab_offset = QPointF(0.0, 0.0)
            self._apply_drag_pos(pos)

    def _apply_drag_pos(self, pos: QPointF) -> None:
        if self._drag_mapping is None:
            return
        scale, ox, oy = self._drag_mapping
        if scale <= 1e-6:
            return
        draw = self._draw_rect()
        clamped_x = max(draw.left(), min(draw.right(), float(pos.x()))) - self._drag_grab_offset.x()
        clamped_y = max(draw.top(), min(draw.bottom(), float(pos.y()))) - self._drag_grab_offset.y()
        lx = (clamped_x - ox) / scale
        ly = (clamped_y - oy) / scale
        self._pad.center_on_logical(lx, ly)

    def _end_drag(self) -> None:
        self._dragging = False
        self._drag_mapping = None
        self._drag_grab_offset = QPointF(0.0, 0.0)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin_drag(event.position())
            if self._dragging:
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self._apply_drag_pos(event.position())
            event.accept()
            return
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._end_drag()
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        event.accept()

    def tabletEvent(self, event: QTabletEvent) -> None:
        etype = event.type()
        if etype == QEvent.Type.TabletPress:
            self._begin_drag(event.position())
        elif etype == QEvent.Type.TabletMove and self._dragging:
            self._apply_drag_pos(event.position())
        elif etype == QEvent.Type.TabletRelease:
            self._end_drag()
        event.accept()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        sheet, vp, _world, scale, ox, oy = self._compute_mapping()
        p = self._pad._palette
        if p.name == BLUE:
            sheet_fill = QColor(186, 212, 245, 24)
            sheet_border = QColor(186, 212, 245, 92)
            vp_fill = QColor(124, 192, 248, 36)
            vp_border = QColor("#7CC0F8")
        elif is_dark_theme(p):
            sheet_fill = QColor(200, 210, 224, 22)
            sheet_border = QColor(180, 190, 206, 86)
            vp_fill = QColor(126, 168, 216, 36)
            vp_border = QColor("#7EA8D8")
        else:
            sheet_fill = QColor(110, 108, 102, 26)
            sheet_border = QColor(90, 88, 82, 95)
            vp_fill = QColor(43, 91, 132, 30)
            vp_border = QColor("#2B5B84")

        painter.save()
        painter.setClipRect(self._draw_rect().adjusted(-2.0, -2.0, 2.0, 2.0))

        sheet_m = QRectF(
            sheet.left() * scale + ox,
            sheet.top() * scale + oy,
            sheet.width() * scale,
            sheet.height() * scale,
        )
        # Contorno tracejado da folha lógica + miolo cinza discreto
        dash_pen = QPen(sheet_border, 1.0, Qt.PenStyle.DashLine)
        painter.setPen(dash_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(sheet_m, 3.0, 3.0)

        inner_m = sheet_m.adjusted(3.0, 3.0, -3.0, -3.0)
        if inner_m.width() > 4.0 and inner_m.height() > 4.0:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sheet_fill)
            painter.drawRoundedRect(inner_m, 2.0, 2.0)

        # Traços reais em escala
        all_strokes = list(self._pad.strokes)
        if self._pad._active_stroke is not None:
            all_strokes.append(self._pad._active_stroke)
        for stroke in all_strokes:
            pts = stroke.points
            if not pts:
                continue
            col = self._pad._resolve_stroke_qcolor(stroke.color_key)
            if len(pts) == 1:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(col)
                painter.drawEllipse(QPointF(pts[0].x * scale + ox, pts[0].y * scale + oy), 1.1, 1.1)
                continue
            path = QPainterPath(QPointF(pts[0].x * scale + ox, pts[0].y * scale + oy))
            for pt in pts[1:]:
                path.lineTo(QPointF(pt.x * scale + ox, pt.y * scale + oy))
            pen = QPen(col, max(1.0, min(2.0, 2.0 * scale + 0.7)), Qt.PenStyle.SolidLine)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        # Retângulo translúcido do viewport atual (recortado dentro da área do minimapa)
        vp_m = QRectF(
            vp.left() * scale + ox,
            vp.top() * scale + oy,
            vp.width() * scale,
            vp.height() * scale,
        )
        painter.setPen(QPen(vp_border, 1.25))
        painter.setBrush(vp_fill)
        painter.drawRoundedRect(vp_m, 2.0, 2.0)
        painter.restore()
        painter.end()


class FlashcardScratchpad(QWidget):
    """Superfície leve de rascunho manuscrito com zoom/pan lógico, mouse e stylus (QTabletEvent).

    Reaproveita `OneEuroStrokeFilter`, `StrokeWidthModulator` e `segment_width_for_pressure`
    de `mdnotes.drawing_model` sem acoplar `DrawCanvas`, paginação ou persistência de deck.
    """

    changed = Signal()
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FlashcardScratchpad")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StaticContents, False)
        self.setAttribute(Qt.WidgetAttribute.WA_TabletTracking, True)
        self.setMouseTracking(True)
        # NoFocus evita roubar Space / 1–4 / D / Esc da tela de revisão de Flashcards
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(DEFAULT_MIN_HEIGHT)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self._palette: Palette = PALETTES[LIGHT]
        self._color_map: dict[str, str] = resolve_scratchpad_colors(self._palette)

        self._tool: str = TOOL_PEN
        self._color_key: str = COLOR_INK
        self._pen_width: float = DEFAULT_PEN_WIDTH
        self._eraser_radius: float = DEFAULT_ERASER_RADIUS
        self._show_dots: bool = True

        self._zoom: float = 1.0
        self._offset_x: float = 0.0
        self._offset_y: float = 0.0
        self._expanded: bool = False

        self._strokes: list[ScratchStroke] = []
        self._undo_stack: list[list[ScratchStroke]] = []
        self._active_stroke: ScratchStroke | None = None
        self._erasing_active: bool = False
        self._eraser_snapshot_taken: bool = False
        self._tablet_active: bool = False
        self._pointer_down: bool = False
        self._panning_active: bool = False
        self._pan_last_pos: QPointF | None = None

        self._pointer_seq: int = 0
        self._last_tablet_pos: QPointF | None = None
        self._last_tablet_ts: float = 0.0
        self._last_tablet_seq: int = 0
        self._tablet_in_proximity: bool = False
        self._last_mouse_pos: QPointF | None = None
        self._last_mouse_ts: float = 0.0
        self._last_mouse_seq: int = 0

        self._filter = OneEuroStrokeFilter.from_smoothing(42.0)
        self._modulator = StrokeWidthModulator(sensitivity=62.0, curva_gamma=0.0)

        # Minimapa recolhível flutuante no canto inferior direito (começa recolhido por padrão)
        self._minimap_visible: bool = False
        self.minimap_panel = FlashcardScratchpadMinimap(self)
        self.minimap_toggle_btn = QToolButton(self)
        self.minimap_toggle_btn.setObjectName("FlashcardsScratchMinimapToggle")
        self.minimap_toggle_btn.setCheckable(True)
        self.minimap_toggle_btn.setChecked(False)
        self.minimap_toggle_btn.setFixedSize(_MINIMAP_TOGGLE_SIZE, _MINIMAP_TOGGLE_SIZE)
        self.minimap_toggle_btn.setIconSize(QSize(14, 14))
        self.minimap_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minimap_toggle_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.minimap_toggle_btn.toggled.connect(self.set_minimap_visible)
        self.minimap_toggle_btn.setIcon(icons.icon("map", self._palette.muted, size=14))
        self.retranslate_ui()
        self._position_minimap()
        self._sync_minimap_toggle_visibility()

    # ------------------------------------------------------------------ #
    # Propriedades e API pública                                         #
    # ------------------------------------------------------------------ #

    @property
    def tool(self) -> str:
        return self._tool

    @property
    def color_key(self) -> str:
        return self._color_key

    @property
    def show_dots(self) -> bool:
        return self._show_dots

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def offset(self) -> tuple[float, float]:
        return (self._offset_x, self._offset_y)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    @property
    def stroke_count(self) -> int:
        return len(self._strokes) + (1 if self._active_stroke is not None else 0)

    @property
    def is_empty(self) -> bool:
        return self.stroke_count == 0

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def strokes(self) -> tuple[ScratchStroke, ...]:
        return tuple(self._strokes)

    def widget_to_logical(self, pos: QPointF) -> QPointF:
        """Converte coordenadas de tela do widget para coordenadas lógicas da folha."""
        return QPointF(
            (float(pos.x()) - self._offset_x) / self._zoom,
            (float(pos.y()) - self._offset_y) / self._zoom,
        )

    def logical_to_widget(self, pos: QPointF) -> QPointF:
        """Converte coordenadas lógicas da folha para coordenadas de tela do widget."""
        return QPointF(
            float(pos.x()) * self._zoom + self._offset_x,
            float(pos.y()) * self._zoom + self._offset_y,
        )

    def _default_cursor(self) -> Qt.CursorShape:
        return (
            Qt.CursorShape.PointingHandCursor
            if self._tool == TOOL_ERASER
            else Qt.CursorShape.CrossCursor
        )

    def set_tool(self, tool: str) -> None:
        norm = TOOL_ERASER if tool == TOOL_ERASER else TOOL_PEN
        if norm == self._tool:
            return
        self._tool = norm
        if not self._panning_active:
            self.setCursor(self._default_cursor())
        self.changed.emit()

    def set_color_key(self, color_key: str) -> None:
        self._color_key = (
            color_key if color_key in SCRATCHPAD_COLOR_KEYS or color_key.startswith("#") else COLOR_INK
        )
        self.set_tool(TOOL_PEN)
        self.changed.emit()

    def set_show_dots(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self._show_dots:
            return
        self._show_dots = val
        self.update()
        self.changed.emit()

    def logical_content_bounds(self) -> QRectF:
        """Retorna o retângulo lógico da folha unido ao bounding box dos traços."""
        pad_w = max(360.0, float(self.width()))
        pad_h = max(220.0, float(self.height()))
        bounds = QRectF(0.0, 0.0, pad_w, pad_h)
        for stroke in self._strokes:
            for pt in stroke.points:
                bounds = bounds.united(QRectF(pt.x - 16.0, pt.y - 16.0, 32.0, 32.0))
        if self._active_stroke is not None:
            for pt in self._active_stroke.points:
                bounds = bounds.united(QRectF(pt.x - 16.0, pt.y - 16.0, 32.0, 32.0))
        return bounds

    def _clamp_offset(self) -> None:
        """Garante offset finito e dentro de uma faixa confortável ao redor da folha e traços."""
        if not math.isfinite(self._offset_x):
            self._offset_x = 0.0
        if not math.isfinite(self._offset_y):
            self._offset_y = 0.0
        if not math.isfinite(self._zoom) or self._zoom <= 0.0:
            self._zoom = 1.0

        bounds = self.logical_content_bounds()
        pad_x = max(240.0, bounds.width() * 0.6)
        pad_y = max(180.0, bounds.height() * 0.6)
        min_cx = bounds.left() - pad_x
        max_cx = bounds.right() + pad_x
        min_cy = bounds.top() - pad_y
        max_cy = bounds.bottom() + pad_y

        vw = float(self.width())
        vh = float(self.height())
        cx = (vw * 0.5 - self._offset_x) / self._zoom
        cy = (vh * 0.5 - self._offset_y) / self._zoom
        clamped_cx = max(min_cx, min(max_cx, cx))
        clamped_cy = max(min_cy, min(max_cy, cy))
        self._offset_x = vw * 0.5 - clamped_cx * self._zoom
        self._offset_y = vh * 0.5 - clamped_cy * self._zoom

    def set_zoom(self, zoom: float, *, anchor: QPointF | None = None) -> None:
        """Define o nível de zoom (0.5–3.0) mantendo o ponto lógico sob `anchor` fixo."""
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
        if abs(clamped - self._zoom) < 1e-6:
            return
        if anchor is None:
            anchor = QPointF(self.width() * 0.5, self.height() * 0.5)
        logical_before = self.widget_to_logical(anchor)
        self._zoom = clamped
        self._offset_x = float(anchor.x()) - logical_before.x() * self._zoom
        self._offset_y = float(anchor.y()) - logical_before.y() * self._zoom
        self._clamp_offset()
        self._sync_minimap_toggle_visibility()
        self.update()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()
        self.zoom_changed.emit(self._zoom)
        self.changed.emit()

    def _mark_tablet_pointer(self, pos: QPointF | None = None) -> None:
        self._pointer_seq += 1
        self._last_tablet_seq = self._pointer_seq
        self._last_tablet_ts = time.monotonic()
        self._tablet_in_proximity = True
        if pos is not None:
            self._last_tablet_pos = QPointF(pos)

    def _mark_mouse_pointer(self, pos: QPointF) -> None:
        self._pointer_seq += 1
        self._last_mouse_seq = self._pointer_seq
        self._last_mouse_ts = time.monotonic()
        self._last_mouse_pos = QPointF(pos)
        self._tablet_in_proximity = False

    def _zoom_anchor_pos(
        self,
        wheel_event: QWheelEvent | None = None,
        *,
        fallback_anchor: QPointF | None = None,
    ) -> QPointF:
        """Retorna a âncora de zoom usando a ordem estrita entre eventos de caneta e mouse."""
        if self._last_tablet_pos is not None and self._last_tablet_seq > self._last_mouse_seq:
            return QPointF(self._last_tablet_pos)
        if fallback_anchor is not None:
            return QPointF(fallback_anchor)
        if wheel_event is not None:
            return QPointF(wheel_event.position())
        if self._last_mouse_pos is not None:
            return QPointF(self._last_mouse_pos)
        return QPointF(self.width() * 0.5, self.height() * 0.5)

    def zoom_in(self, *, anchor: QPointF | None = None) -> None:
        target = anchor if anchor is not None else self._zoom_anchor_pos()
        self.set_zoom(self._zoom * ZOOM_STEP_FACTOR, anchor=target)

    def zoom_out(self, *, anchor: QPointF | None = None) -> None:
        target = anchor if anchor is not None else self._zoom_anchor_pos()
        self.set_zoom(self._zoom / ZOOM_STEP_FACTOR, anchor=target)

    def pan_by(self, dx: float, dy: float) -> None:
        """Desloca a folha em pixels de tela sem criar traços."""
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return
        self._offset_x += float(dx)
        self._offset_y += float(dy)
        self._clamp_offset()
        self._sync_minimap_toggle_visibility()
        self.update()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()

    def center_on_logical(self, lx: float, ly: float) -> None:
        """Centraliza o viewport na coordenada lógica `(lx, ly)` sem criar traços."""
        if not (math.isfinite(lx) and math.isfinite(ly)):
            return
        self._offset_x = float(self.width()) * 0.5 - float(lx) * self._zoom
        self._offset_y = float(self.height()) * 0.5 - float(ly) * self._zoom
        self._clamp_offset()
        self._sync_minimap_toggle_visibility()
        self.update()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()

    @property
    def is_minimap_visible(self) -> bool:
        return self._minimap_visible

    def _is_view_transformed(self) -> bool:
        return (
            abs(self._zoom - 1.0) >= 1e-4
            or abs(self._offset_x) >= 1.0
            or abs(self._offset_y) >= 1.0
        )

    def _sync_minimap_toggle_visibility(self) -> None:
        self.minimap_toggle_btn.setVisible(self._minimap_visible or self._is_view_transformed())

    def set_minimap_visible(self, visible: bool) -> None:
        flag = bool(visible)
        self._minimap_visible = flag
        if self.minimap_toggle_btn.isChecked() != flag:
            self.minimap_toggle_btn.blockSignals(True)
            self.minimap_toggle_btn.setChecked(flag)
            self.minimap_toggle_btn.blockSignals(False)
        self.minimap_panel.setVisible(flag)
        self._sync_minimap_toggle_visibility()
        self.retranslate_ui()
        self._position_minimap()
        if flag:
            self.minimap_panel.raise_()
            self.minimap_toggle_btn.raise_()
            self.minimap_panel.update()

    def toggle_minimap(self) -> None:
        self.set_minimap_visible(not self._minimap_visible)

    def minimap_viewport_rect(self) -> QRectF:
        """Retorna o retângulo atual do viewport em coordenadas do minimapa."""
        return self.minimap_panel.viewport_rect_in_minimap()

    def _position_minimap(self) -> None:
        w = max(0, self.width())
        h = max(0, self.height())
        margin = 8
        tx = max(margin, w - _MINIMAP_TOGGLE_SIZE - margin)
        ty = max(margin, h - _MINIMAP_TOGGLE_SIZE - margin)
        self.minimap_toggle_btn.move(tx, ty)
        # Painel flutuante à esquerda do botão de toggle (ou acima se o widget for estreito)
        if w >= _MINIMAP_W + _MINIMAP_TOGGLE_SIZE + margin * 3:
            px = max(margin, tx - _MINIMAP_W - 6)
            py = max(margin, h - _MINIMAP_H - margin)
        else:
            px = max(margin, w - _MINIMAP_W - margin)
            py = max(margin, ty - _MINIMAP_H - 6)
        self.minimap_panel.move(px, py)
        self.minimap_toggle_btn.raise_()
        if self.minimap_panel.isVisible():
            self.minimap_panel.raise_()

    def retranslate_ui(self) -> None:
        self.minimap_toggle_btn.setToolTip(
            i18n.tr(
                "flashcards.scratchpad.minimap_hide_tooltip"
                if self._minimap_visible
                else "flashcards.scratchpad.minimap_show_tooltip"
            )
        )
        self.minimap_panel.retranslate_ui()

    def reset_view(self) -> None:
        """Restaura zoom (100%) e deslocamento (0, 0) para o padrão limpo."""
        zoom_diff = abs(self._zoom - 1.0) >= 1e-6
        offset_diff = abs(self._offset_x) >= 1e-6 or abs(self._offset_y) >= 1e-6
        if not zoom_diff and not offset_diff:
            return
        self._zoom = 1.0
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._sync_minimap_toggle_visibility()
        self.update()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()
        if zoom_diff:
            self.zoom_changed.emit(self._zoom)
        self.changed.emit()

    def fit_to_strokes(self, padding: float = 24.0) -> bool:
        """Enquadra todos os traços existentes na área visível dentro dos limites de zoom."""
        all_strokes = list(self._strokes)
        if self._active_stroke is not None:
            all_strokes.append(self._active_stroke)
        points = [pt for st in all_strokes for pt in st.points]
        if not points:
            self.reset_view()
            return False

        min_x = min(pt.x - pt.width * 0.5 for pt in points)
        max_x = max(pt.x + pt.width * 0.5 for pt in points)
        min_y = min(pt.y - pt.width * 0.5 for pt in points)
        max_y = max(pt.y + pt.width * 0.5 for pt in points)

        vw = max(40.0, float(self.width()))
        vh = max(40.0, float(self.height()))
        content_w = max(1.0, max_x - min_x)
        content_h = max(1.0, max_y - min_y)
        avail_w = max(16.0, vw - 2.0 * padding)
        avail_h = max(16.0, vh - 2.0 * padding)

        target_zoom = max(MIN_ZOOM, min(MAX_ZOOM, min(avail_w / content_w, avail_h / content_h)))
        cx = (min_x + max_x) * 0.5
        cy = (min_y + max_y) * 0.5

        zoom_diff = abs(target_zoom - self._zoom) >= 1e-6
        self._zoom = target_zoom
        self._offset_x = vw * 0.5 - cx * self._zoom
        self._offset_y = vh * 0.5 - cy * self._zoom
        self._clamp_offset()
        self._sync_minimap_toggle_visibility()
        self.update()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()
        if zoom_diff:
            self.zoom_changed.emit(self._zoom)
        self.changed.emit()
        return True

    def set_expanded(self, expanded: bool) -> None:
        """Alterna altura mínima expandida para dar mais área vertical de escrita."""
        flag = bool(expanded)
        if flag == self._expanded:
            return
        self._expanded = flag
        self.setMinimumHeight(EXPANDED_MIN_HEIGHT if flag else DEFAULT_MIN_HEIGHT)
        self.updateGeometry()
        self.update()
        self.changed.emit()

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._color_map = resolve_scratchpad_colors(palette)
        self.minimap_toggle_btn.setIcon(icons.icon("map", palette.muted, size=14))
        self.minimap_panel.apply_theme(palette)
        self.update()

    def _push_undo_snapshot(self) -> None:
        self._undo_stack.append(list(self._strokes))
        if len(self._undo_stack) > _MAX_UNDO_STEPS:
            del self._undo_stack[0]

    def undo(self) -> bool:
        if self._active_stroke is not None:
            self._active_stroke = None
            self._pointer_down = False
            self._tablet_active = False
            self.update()
            self.changed.emit()
            return True
        if not self._undo_stack:
            return False
        self._strokes = self._undo_stack.pop()
        self.update()
        self.changed.emit()
        return True

    def clear(self, *, keep_undo: bool = False) -> None:
        """Limpa os traços e, no reset completo (`keep_undo=False`), restaura zoom, pan e altura."""
        had_strokes = bool(self._strokes or self._active_stroke is not None)
        if had_strokes:
            if keep_undo:
                self._push_undo_snapshot()
            else:
                self._undo_stack.clear()
            self._strokes.clear()
            self._active_stroke = None
        elif not keep_undo:
            self._undo_stack.clear()

        self._pointer_down = False
        self._tablet_active = False
        self._erasing_active = False
        self._eraser_snapshot_taken = False
        self._panning_active = False
        self._pan_last_pos = None

        zoom_changed = False
        view_changed = False
        if not keep_undo:
            if abs(self._zoom - 1.0) >= 1e-6:
                self._zoom = 1.0
                zoom_changed = True
                view_changed = True
            if abs(self._offset_x) >= 1e-6 or abs(self._offset_y) >= 1e-6:
                self._offset_x = 0.0
                self._offset_y = 0.0
                view_changed = True
            if self._expanded:
                self._expanded = False
                self.setMinimumHeight(DEFAULT_MIN_HEIGHT)
                self.updateGeometry()
                view_changed = True
            self._sync_minimap_toggle_visibility()

        if had_strokes or view_changed:
            self.update()
            if zoom_changed:
                self.zoom_changed.emit(self._zoom)
            self.changed.emit()

    # ------------------------------------------------------------------ #
    # Entrada de mouse e stylus (QTabletEvent) em coordenadas lógicas    #
    # ------------------------------------------------------------------ #

    def _begin_input(self, pos: QPointF, pressure: float, *, force_eraser: bool = False) -> None:
        self._pointer_down = True
        logical = self.widget_to_logical(pos)
        use_eraser = force_eraser or self._tool == TOOL_ERASER
        if use_eraser:
            self._erasing_active = True
            self._eraser_snapshot_taken = False
            self._erase_at(logical)
            return

        self._erasing_active = False
        now = time.monotonic()
        self._filter.reset()
        self._modulator.reset()
        fx, fy, fp = self._filter.filter(logical.x(), logical.y(), pressure, now)
        eff_p = self._modulator.update(fx, fy, fp, now)
        width = segment_width_for_pressure(self._pen_width, eff_p)
        self._active_stroke = ScratchStroke(
            color_key=self._color_key,
            points=[ScratchPoint(fx, fy, width)],
        )
        self.update()

    def _move_input(self, pos: QPointF, pressure: float) -> None:
        if not self._pointer_down:
            return
        logical = self.widget_to_logical(pos)
        if self._erasing_active:
            self._erase_at(logical)
            return
        if self._active_stroke is None:
            return

        now = time.monotonic()
        fx, fy, fp = self._filter.filter(logical.x(), logical.y(), pressure, now)
        pts = self._active_stroke.points
        if pts:
            last = pts[-1]
            if math.hypot(fx - last.x, fy - last.y) < (0.75 / self._zoom):
                return
        eff_p = self._modulator.update(fx, fy, fp, now)
        width = segment_width_for_pressure(self._pen_width, eff_p)
        pts.append(ScratchPoint(fx, fy, width))
        self.update()

    def _end_input(self) -> None:
        if not self._pointer_down:
            return
        self._pointer_down = False
        if self._erasing_active:
            self._erasing_active = False
            if self._eraser_snapshot_taken:
                self._eraser_snapshot_taken = False
                self.changed.emit()
            return
        if self._active_stroke is not None:
            stroke = self._active_stroke
            self._active_stroke = None
            if stroke.points:
                self._push_undo_snapshot()
                self._strokes.append(stroke)
                self.update()
                self.changed.emit()

    def _erase_at(self, logical_pos: QPointF) -> None:
        if not self._strokes:
            return
        px = float(logical_pos.x())
        py = float(logical_pos.y())
        logical_radius = self._eraser_radius / self._zoom
        rad_sq = logical_radius * logical_radius
        kept: list[ScratchStroke] = []
        hit_any = False
        for stroke in self._strokes:
            if self._stroke_hit(stroke, px, py, rad_sq):
                hit_any = True
            else:
                kept.append(stroke)
        if hit_any:
            if not self._eraser_snapshot_taken:
                self._push_undo_snapshot()
                self._eraser_snapshot_taken = True
            self._strokes = kept
            self.update()

    @staticmethod
    def _stroke_hit(stroke: ScratchStroke, px: float, py: float, rad_sq: float) -> bool:
        pts = stroke.points
        if not pts:
            return False
        if len(pts) == 1:
            dx = px - pts[0].x
            dy = py - pts[0].y
            return dx * dx + dy * dy <= rad_sq
        for i in range(len(pts) - 1):
            a = pts[i]
            b = pts[i + 1]
            if _point_to_segment_distance_sq(px, py, a.x, a.y, b.x, b.y) <= rad_sq:
                return True
        return False

    def event(self, event: QEvent) -> bool:
        etype = event.type()
        if etype == QEvent.Type.TabletEnterProximity:
            pos = QPointF(event.position()) if isinstance(event, QTabletEvent) else None
            self._mark_tablet_pointer(pos)
        elif etype == QEvent.Type.TabletLeaveProximity:
            self._tablet_in_proximity = False
        return super().event(event)

    def tabletEvent(self, event: QTabletEvent) -> None:
        etype = event.type()
        pos = QPointF(event.position())
        if etype == QEvent.Type.TabletLeaveProximity:
            self._tablet_in_proximity = False
            super().tabletEvent(event)
            return
        self._mark_tablet_pointer(pos)

        is_eraser_tip = event.pointerType() == QPointingDevice.PointerType.Eraser
        pressure = max(0.0, min(1.0, float(event.pressure())))
        if etype == QTabletEvent.Type.TabletPress:
            self._tablet_active = True
            self._begin_input(pos, pressure, force_eraser=is_eraser_tip)
            event.accept()
            return
        if etype == QTabletEvent.Type.TabletMove:
            if self._tablet_active:
                self._move_input(pos, pressure)
                event.accept()
                return
            # Hover da caneta: atualiza âncora sem criar traço
            event.accept()
            return
        elif etype == QTabletEvent.Type.TabletRelease:
            if self._tablet_active:
                self._end_input()
                self._tablet_active = False
                event.accept()
                return
        super().tabletEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._tablet_active:
            event.accept()
            return
        if event.source() == Qt.MouseEventSource.MouseEventNotSynthesized:
            self._mark_mouse_pointer(event.position())
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning_active = True
            self._pan_last_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin_input(event.position(), 1.0)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._tablet_active:
            event.accept()
            return
        if event.source() == Qt.MouseEventSource.MouseEventNotSynthesized:
            self._mark_mouse_pointer(event.position())
        if self._panning_active and (event.buttons() & Qt.MouseButton.MiddleButton):
            cur = event.position()
            if self._pan_last_pos is not None:
                self.pan_by(cur.x() - self._pan_last_pos.x(), cur.y() - self._pan_last_pos.y())
            self._pan_last_pos = cur
            event.accept()
            return
        if self._pointer_down and (event.buttons() & Qt.MouseButton.LeftButton):
            self._move_input(event.position(), 1.0)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._tablet_active:
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton and self._panning_active:
            self._panning_active = False
            self._pan_last_pos = None
            self.setCursor(self._default_cursor())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._pointer_down:
            self._end_input()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def handle_zoom_wheel(
        self,
        event: QWheelEvent,
        *,
        anchor: QPointF | None = None,
    ) -> bool:
        """Processa Ctrl+Wheel (incluindo corrida uinput/Wayland, ticks fracionados e pixelDelta)."""
        effective_mods = event.modifiers() | QGuiApplication.keyboardModifiers()
        if not bool(effective_mods & Qt.KeyboardModifier.ControlModifier):
            return False

        angle = event.angleDelta()
        pixel = event.pixelDelta()
        if angle.y() != 0:
            steps = float(angle.y()) / 120.0
        elif angle.x() != 0:
            steps = float(angle.x()) / 120.0
        elif pixel.y() != 0:
            steps = float(pixel.y()) / 80.0
        elif pixel.x() != 0:
            steps = float(pixel.x()) / 80.0
        else:
            steps = 0.0

        if steps != 0.0:
            clamped_steps = max(-3.0, min(3.0, steps))
            factor = 1.15 ** clamped_steps
            target_anchor = self._zoom_anchor_pos(event, fallback_anchor=anchor)
            self.set_zoom(self._zoom * factor, anchor=target_anchor)
        event.accept()
        return True

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.handle_zoom_wheel(event):
            return

        effective_mods = event.modifiers() | QGuiApplication.keyboardModifiers()
        angle = event.angleDelta()
        pixel = event.pixelDelta()

        # Pan suave com roda do mouse (Shift+Wheel faz pan horizontal)
        if effective_mods & Qt.KeyboardModifier.ShiftModifier:
            raw = angle.y() if angle.y() != 0 else (angle.x() or pixel.y() or pixel.x())
            if raw != 0:
                self.pan_by(float(raw) * 0.35, 0.0)
            event.accept()
            return

        dx = float(angle.x()) * 0.35 if angle.x() != 0 else float(pixel.x())
        dy = float(angle.y()) * 0.35 if angle.y() != 0 else float(pixel.y())
        if dx != 0.0 or dy != 0.0:
            self.pan_by(dx, dy)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Trata apenas atalhos com Ctrl; preserva Space, 1–4, D e Esc para os Flashcards
        mods = event.modifiers()
        has_ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        if has_ctrl:
            key = event.key()
            if key == Qt.Key.Key_Z and not bool(mods & Qt.KeyboardModifier.ShiftModifier):
                if self.undo():
                    event.accept()
                    return
            elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self.zoom_in()
                event.accept()
                return
            elif key == Qt.Key.Key_Minus:
                self.zoom_out()
                event.accept()
                return
            elif key == Qt.Key.Key_0:
                self.reset_view()
                event.accept()
                return
        event.ignore()

    # ------------------------------------------------------------------ #
    # Renderização HiDPI suave com QPainter no espaço lógico             #
    # ------------------------------------------------------------------ #

    def _resolve_stroke_qcolor(self, color_key: str) -> QColor:
        hex_val = self._color_map.get(color_key, color_key)
        col = QColor(hex_val)
        return col if col.isValid() else QColor(self._color_map[COLOR_INK])

    def _paint_dots(self, painter: QPainter) -> None:
        if not self._show_dots:
            return
        low_zoom_boost = 16 if self._zoom < 0.85 else 0
        if self._palette.name == BLUE:
            dot_col = QColor(190, 214, 242, 48 + low_zoom_boost)
        elif is_dark_theme(self._palette):
            dot_col = QColor(186, 196, 214, 44 + low_zoom_boost)
        else:
            dot_col = QColor(90, 88, 82, 46 + low_zoom_boost)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_col)

        step = float(DOT_GRID_SPACING)
        if step * self._zoom < 14.0:
            step *= 2.0

        left = -self._offset_x / self._zoom
        top = -self._offset_y / self._zoom
        right = (float(self.width()) - self._offset_x) / self._zoom
        bottom = (float(self.height()) - self._offset_y) / self._zoom

        start_x = math.floor(left / step) * step + step * 0.5
        start_y = math.floor(top / step) * step + step * 0.5
        # Mantém raio mínimo em pixels de tela (~1.05px) para não sumir em zoom 50%
        radius = max(1.05 / self._zoom, min(1.25, 0.95 / math.sqrt(self._zoom)))

        y = start_y
        while y <= bottom + step:
            x = start_x
            while x <= right + step:
                painter.drawEllipse(QPointF(x, y), radius, radius)
                x += step
            y += step
        painter.restore()

    def _paint_stroke(self, painter: QPainter, stroke: ScratchStroke) -> None:
        pts = stroke.points
        if not pts:
            return
        col = self._resolve_stroke_qcolor(stroke.color_key)
        if len(pts) == 1:
            p0 = pts[0]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            r = max(0.8, p0.width * 0.5)
            painter.drawEllipse(QPointF(p0.x, p0.y), r, r)
            return

        painter.setBrush(Qt.BrushStyle.NoBrush)
        if len(pts) == 2:
            p0, p1 = pts[0], pts[1]
            pen = QPen(
                col,
                (p0.width + p1.width) * 0.5,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            painter.drawLine(QPointF(p0.x, p0.y), QPointF(p1.x, p1.y))
            return

        # Curva quadrática suave por pontos médios com variação orgânica de espessura
        prev_mid_x = pts[0].x
        prev_mid_y = pts[0].y
        for i in range(1, len(pts)):
            curr = pts[i]
            prev = pts[i - 1]
            if i < len(pts) - 1:
                nxt = pts[i + 1]
                mid_x = (curr.x + nxt.x) * 0.5
                mid_y = (curr.y + nxt.y) * 0.5
            else:
                mid_x = curr.x
                mid_y = curr.y
            seg_w = max(0.8, (prev.width + curr.width) * 0.5)
            pen = QPen(
                col,
                seg_w,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(pen)
            path = QPainterPath(QPointF(prev_mid_x, prev_mid_y))
            path.quadTo(QPointF(curr.x, curr.y), QPointF(mid_x, mid_y))
            painter.drawPath(path)
            prev_mid_x = mid_x
            prev_mid_y = mid_y

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_minimap()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.save()
        painter.translate(self._offset_x, self._offset_y)
        painter.scale(self._zoom, self._zoom)
        self._paint_dots(painter)
        for stroke in self._strokes:
            self._paint_stroke(painter, stroke)
        if self._active_stroke is not None:
            self._paint_stroke(painter, self._active_stroke)
        painter.restore()
        painter.end()
        if self.minimap_panel.isVisible():
            self.minimap_panel.update()
