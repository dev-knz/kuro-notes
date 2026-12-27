"""Widget leve e efêmero de rascunho manuscrito (scratchpad) para revisão de Flashcards."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QEvent, QPointF, Qt, Signal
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
from PySide6.QtWidgets import QSizePolicy, QWidget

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

        self._last_tablet_pos: QPointF | None = None
        self._last_tablet_ts: float = 0.0
        self._tablet_in_proximity: bool = False
        self._last_mouse_pos: QPointF | None = None
        self._last_mouse_ts: float = 0.0

        self._filter = OneEuroStrokeFilter.from_smoothing(42.0)
        self._modulator = StrokeWidthModulator(sensitivity=62.0, curva_gamma=0.0)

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
        self.update()
        self.zoom_changed.emit(self._zoom)
        self.changed.emit()

    def _zoom_anchor_pos(
        self,
        wheel_event: QWheelEvent | None = None,
        *,
        fallback_anchor: QPointF | None = None,
    ) -> QPointF:
        """Retorna a âncora de zoom priorizando a ponta da caneta quando em proximidade ou mais recente."""
        if self._last_tablet_pos is not None and (
            self._tablet_in_proximity or self._last_tablet_ts >= self._last_mouse_ts
        ):
            if self._last_tablet_ts >= self._last_mouse_ts:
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
        self.update()

    def reset_view(self) -> None:
        """Restaura zoom (100%) e deslocamento (0, 0) para o padrão limpo."""
        zoom_diff = abs(self._zoom - 1.0) >= 1e-6
        offset_diff = abs(self._offset_x) >= 1e-6 or abs(self._offset_y) >= 1e-6
        if not zoom_diff and not offset_diff:
            return
        self._zoom = 1.0
        self._offset_x = 0.0
        self._offset_y = 0.0
        self.update()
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
        self.update()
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
            self._tablet_in_proximity = True
            self._last_tablet_ts = time.monotonic()
            if isinstance(event, QTabletEvent):
                self._last_tablet_pos = QPointF(event.position())
        elif etype == QEvent.Type.TabletLeaveProximity:
            self._tablet_in_proximity = False
        return super().event(event)

    def tabletEvent(self, event: QTabletEvent) -> None:
        etype = event.type()
        pos = QPointF(event.position())
        now = time.monotonic()
        if etype == QEvent.Type.TabletLeaveProximity:
            self._tablet_in_proximity = False
            super().tabletEvent(event)
            return
        self._tablet_in_proximity = True
        self._last_tablet_pos = pos
        self._last_tablet_ts = now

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
            self._last_mouse_pos = QPointF(event.position())
            self._last_mouse_ts = time.monotonic()
            self._tablet_in_proximity = False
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
            self._last_mouse_pos = QPointF(event.position())
            self._last_mouse_ts = time.monotonic()
            self._tablet_in_proximity = False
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
