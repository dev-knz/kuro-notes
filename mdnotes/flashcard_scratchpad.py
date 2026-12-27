"""Widget leve e efêmero de rascunho manuscrito (scratchpad) para revisão de Flashcards."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPointingDevice,
    QTabletEvent,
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
    """Superfície leve de rascunho manuscrito com suporte a mouse e stylus (QTabletEvent).

    Reaproveita `OneEuroStrokeFilter`, `StrokeWidthModulator` e `segment_width_for_pressure`
    de `mdnotes.drawing_model` sem acoplar `DrawCanvas`, paginação ou persistência de deck.
    """

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FlashcardScratchpad")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StaticContents, False)
        self.setMouseTracking(False)
        # NoFocus evita roubar Space / 1–4 / Esc da tela de revisão de Flashcards
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(140)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self._palette: Palette = PALETTES[LIGHT]
        self._color_map: dict[str, str] = resolve_scratchpad_colors(self._palette)

        self._tool: str = TOOL_PEN
        self._color_key: str = COLOR_INK
        self._pen_width: float = DEFAULT_PEN_WIDTH
        self._eraser_radius: float = DEFAULT_ERASER_RADIUS
        self._show_dots: bool = True

        self._strokes: list[ScratchStroke] = []
        self._undo_stack: list[list[ScratchStroke]] = []
        self._active_stroke: ScratchStroke | None = None
        self._erasing_active: bool = False
        self._eraser_snapshot_taken: bool = False
        self._tablet_active: bool = False
        self._pointer_down: bool = False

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

    def set_tool(self, tool: str) -> None:
        norm = TOOL_ERASER if tool == TOOL_ERASER else TOOL_PEN
        if norm == self._tool:
            return
        self._tool = norm
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if norm == TOOL_ERASER
            else Qt.CursorShape.CrossCursor
        )
        self.changed.emit()

    def set_color_key(self, color_key: str) -> None:
        self._color_key = color_key if color_key in SCRATCHPAD_COLOR_KEYS or color_key.startswith("#") else COLOR_INK
        self.set_tool(TOOL_PEN)
        self.changed.emit()

    def set_show_dots(self, enabled: bool) -> None:
        val = bool(enabled)
        if val == self._show_dots:
            return
        self._show_dots = val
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
        if not self._strokes and self._active_stroke is None:
            if not keep_undo:
                self._undo_stack.clear()
            return
        if keep_undo:
            self._push_undo_snapshot()
        else:
            self._undo_stack.clear()
        self._strokes.clear()
        self._active_stroke = None
        self._pointer_down = False
        self._tablet_active = False
        self._erasing_active = False
        self._eraser_snapshot_taken = False
        self.update()
        self.changed.emit()

    # ------------------------------------------------------------------ #
    # Entrada de mouse e stylus (QTabletEvent)                           #
    # ------------------------------------------------------------------ #

    def _begin_input(self, pos: QPointF, pressure: float, *, force_eraser: bool = False) -> None:
        self._pointer_down = True
        use_eraser = force_eraser or self._tool == TOOL_ERASER
        if use_eraser:
            self._erasing_active = True
            self._eraser_snapshot_taken = False
            self._erase_at(pos)
            return

        self._erasing_active = False
        now = time.monotonic()
        self._filter.reset()
        self._modulator.reset()
        fx, fy, fp = self._filter.filter(pos.x(), pos.y(), pressure, now)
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
        if self._erasing_active:
            self._erase_at(pos)
            return
        if self._active_stroke is None:
            return

        now = time.monotonic()
        fx, fy, fp = self._filter.filter(pos.x(), pos.y(), pressure, now)
        pts = self._active_stroke.points
        if pts:
            last = pts[-1]
            if math.hypot(fx - last.x, fy - last.y) < 0.75:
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

    def _erase_at(self, pos: QPointF) -> None:
        if not self._strokes:
            return
        px = float(pos.x())
        py = float(pos.y())
        rad_sq = self._eraser_radius * self._eraser_radius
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

    def tabletEvent(self, event: QTabletEvent) -> None:
        etype = event.type()
        is_eraser_tip = event.pointerType() == QPointingDevice.PointerType.Eraser
        pos = event.position()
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
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin_input(event.position(), 1.0)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._tablet_active:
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
        if event.button() == Qt.MouseButton.LeftButton and self._pointer_down:
            self._end_input()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Trata apenas Ctrl+Z quando focado; preserva Space, 1–4, Esc e demais atalhos de estudo
        if (
            event.key() == Qt.Key.Key_Z
            and bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            and not bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        ):
            if self.undo():
                event.accept()
                return
        event.ignore()

    # ------------------------------------------------------------------ #
    # Renderização HiDPI suave com QPainter                              #
    # ------------------------------------------------------------------ #

    def _resolve_stroke_qcolor(self, color_key: str) -> QColor:
        hex_val = self._color_map.get(color_key, color_key)
        col = QColor(hex_val)
        return col if col.isValid() else QColor(self._color_map[COLOR_INK])

    def _paint_dots(self, painter: QPainter) -> None:
        if not self._show_dots:
            return
        if self._palette.name == BLUE:
            dot_col = QColor(186, 210, 238, 34)
        elif is_dark_theme(self._palette):
            dot_col = QColor(180, 190, 206, 30)
        else:
            dot_col = QColor(90, 88, 82, 34)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_col)
        w = self.width()
        h = self.height()
        step = DOT_GRID_SPACING
        y = step // 2
        while y < h:
            x = step // 2
            while x < w:
                painter.drawEllipse(QPointF(float(x), float(y)), 0.9, 0.9)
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
        self._paint_dots(painter)
        for stroke in self._strokes:
            self._paint_stroke(painter, stroke)
        if self._active_stroke is not None:
            self._paint_stroke(painter, self._active_stroke)
        painter.end()
