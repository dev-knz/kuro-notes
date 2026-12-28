"""Widgets nativos `QPainter` minimalistas para estatísticas e heatmap de estudo.

Zero dependências externas (sem matplotlib/pyqtgraph), com suporte a HiDPI nativo
e harmonia nos 3 temas do Kuro Notes (`light`, `dark` e `blue`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from .pomodoro_log import format_focus_duration
from .study_stats import DeckMasteryStat, ForecastDay, HeatmapDay, HeatmapSeries, SubjectStat
from .theme import BLUE, LIGHT, PALETTES, Palette, create_mono_font, create_ui_font, is_dark_theme
from .tooltip import get_tooltip_controller

METRIC_COMBINED = "combined"
METRIC_FOCUS = "focus"
METRIC_REVIEWS = "reviews"


def _show_compact_tooltip(global_pos: QPoint, text: str, palette: Palette) -> None:
    ctrl = get_tooltip_controller()
    if ctrl is not None:
        ctrl.apply_theme(palette)
        ctrl.bubble.show_at(global_pos, text)


def _hide_compact_tooltip() -> None:
    ctrl = get_tooltip_controller()
    if ctrl is not None:
        ctrl.hide_tooltip()


@dataclass(frozen=True)
class StatsPalette:
    """Paleta tonal derivada do tema ativo para gráficos e heatmap."""

    heatmap_levels: tuple[QColor, QColor, QColor, QColor, QColor]
    bar_fill: QColor
    bar_fill_muted: QColor
    bar_track: QColor
    overdue_fill: QColor
    mastered_fill: QColor
    review_fill: QColor
    learning_fill: QColor
    new_fill: QColor
    text: QColor
    text_strong: QColor
    muted: QColor
    border: QColor
    hover_ring: QColor


def stats_colors(palette: Palette | None) -> StatsPalette:
    """Gera cores discretas e harmônicas para os 3 temas (`blue`, `dark`, `light`)."""
    p = palette or PALETTES[LIGHT]
    is_blue = p.name == BLUE
    is_dark = is_dark_theme(p)

    if is_blue:
        levels = (
            QColor("#243A59"),
            QColor("#2F4F7A"),
            QColor("#416CA3"),
            QColor("#5A8EC9"),
            QColor("#7DB8F2"),
        )
        return StatsPalette(
            heatmap_levels=levels,
            bar_fill=QColor("#6CA8E3"),
            bar_fill_muted=QColor("#4A77A8"),
            bar_track=QColor(190, 216, 248, 28),
            overdue_fill=QColor("#CE867B"),
            mastered_fill=QColor("#6E9E8B"),
            review_fill=QColor("#6898C9"),
            learning_fill=QColor("#BDA06E"),
            new_fill=QColor(190, 216, 248, 46),
            text=QColor(p.text),
            text_strong=QColor(p.text_strong),
            muted=QColor(p.muted),
            border=QColor(190, 216, 248, 38),
            hover_ring=QColor("#A8CEF7"),
        )

    if is_dark:
        levels = (
            QColor("#252932"),
            QColor("#2D3A49"),
            QColor("#3E556E"),
            QColor("#547496"),
            QColor("#7AA3CC"),
        )
        return StatsPalette(
            heatmap_levels=levels,
            bar_fill=QColor("#6D8FB3"),
            bar_fill_muted=QColor("#4D6580"),
            bar_track=QColor(255, 255, 255, 18),
            overdue_fill=QColor("#C97B70"),
            mastered_fill=QColor("#67917D"),
            review_fill=QColor("#6A8BAE"),
            learning_fill=QColor("#B69765"),
            new_fill=QColor(255, 255, 255, 34),
            text=QColor(p.text),
            text_strong=QColor(p.text_strong),
            muted=QColor(p.muted),
            border=QColor(255, 255, 255, 28),
            hover_ring=QColor("#9FB8D4"),
        )

    # Claro (LIGHT)
    levels = (
        QColor("#EAE7DF"),
        QColor("#CFDDE7"),
        QColor("#9EBBD0"),
        QColor("#608EB1"),
        QColor("#2B5B84"),
    )
    return StatsPalette(
        heatmap_levels=levels,
        bar_fill=QColor("#3E6E96"),
        bar_fill_muted=QColor("#7BA0BE"),
        bar_track=QColor(28, 28, 26, 18),
        overdue_fill=QColor("#B86D5B"),
        mastered_fill=QColor("#5C8773"),
        review_fill=QColor("#4A7499"),
        learning_fill=QColor("#B3925B"),
        new_fill=QColor(28, 28, 26, 32),
        text=QColor(p.text),
        text_strong=QColor(p.text_strong),
        muted=QColor(p.muted),
        border=QColor(28, 28, 26, 28),
        hover_ring=QColor("#2B5B84"),
    )


def _rounded_rect_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    r = min(radius, rect.width() * 0.5, rect.height() * 0.5)
    path.addRoundedRect(rect, r, r)
    return path


class StudyHeatmapWidget(QWidget):
    """Grade de atividade diária estilo contribuições desenhada via `QPainter`."""

    day_clicked = Signal(object)  # datetime.date

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudyHeatmapWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._series: HeatmapSeries = HeatmapSeries(days=())
        self._metric: str = METRIC_COMBINED
        self._hovered_idx: int = -1
        self._cell_rects: list[tuple[QRectF, HeatmapDay]] = []

        self._weekday_labels: tuple[str, str, str] = ("Mon", "Wed", "Fri")
        self._month_labels: tuple[str, ...] = (
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        )
        self._legend_less: str = "Less"
        self._legend_more: str = "More"
        self._tooltip_formatter: Callable[[HeatmapDay], str] | None = None

    @property
    def metric(self) -> str:
        return self._metric

    def set_series(self, series: HeatmapSeries) -> None:
        self._series = series
        self._hovered_idx = -1
        self._cell_rects = []
        _hide_compact_tooltip()
        self.updateGeometry()
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._cell_rects = []
        self._hovered_idx = -1
        _hide_compact_tooltip()

    def set_metric(self, metric: str) -> None:
        if metric in (METRIC_COMBINED, METRIC_FOCUS, METRIC_REVIEWS) and metric != self._metric:
            self._metric = metric
            self.update()

    def set_labels(
        self,
        *,
        weekdays: tuple[str, str, str] | None = None,
        months: tuple[str, ...] | None = None,
        less: str | None = None,
        more: str | None = None,
        tooltip_formatter: Callable[[HeatmapDay], str] | None = None,
    ) -> None:
        if weekdays is not None and len(weekdays) == 3:
            self._weekday_labels = weekdays
        if months is not None and len(months) == 12:
            self._month_labels = months
        if less is not None:
            self._legend_less = less
        if more is not None:
            self._legend_more = more
        if tooltip_formatter is not None:
            self._tooltip_formatter = tooltip_formatter
        self.update()

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(820, 206)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 202)

    def _level_for_day(self, day: HeatmapDay) -> int:
        if self._metric == METRIC_FOCUS:
            return day.level_focus
        if self._metric == METRIC_REVIEWS:
            return day.level_reviews
        return day.level_combined

    def tooltip_for_day(self, day: HeatmapDay) -> str:
        if self._tooltip_formatter is not None:
            return self._tooltip_formatter(day)
        date_str = day.day.strftime("%Y-%m-%d")
        focus_str = format_focus_duration(day.focus_minutes)
        return f"{date_str} — {focus_str} · {day.review_count} cards"

    def _compute_layout(
        self,
    ) -> tuple[list[tuple[QRectF, HeatmapDay]], list[tuple[float, str]], float, float, float, float]:
        days = self._series.days
        if not days:
            return [], [], 0.0, 0.0, 0.0, 0.0

        # Alinha linhas com Domingo=0 .. Sábado=6 (mesmo padrão do CalendarView)
        def _sun_zero(d: date) -> int:
            return (d.weekday() + 1) % 7

        first_row = _sun_zero(days[0].day)
        total_slots = first_row + len(days)
        num_weeks = max(1, (total_slots + 6) // 7)

        left_pad = 36.0
        right_pad = 6.0
        top_pad = 22.0
        avail_w = max(80.0, float(self.width()) - left_pad - right_pad)

        gap = 3.5 if avail_w >= num_weeks * 19 else (3.0 if avail_w >= num_weeks * 12 else 2.0)
        cell = min(18.0, max(8.0, (avail_w - gap * (num_weeks - 1)) / num_weeks))
        grid_w = num_weeks * cell + max(0, num_weeks - 1) * gap
        origin_x = left_pad + max(0.0, (avail_w - grid_w) * 0.5)

        rects: list[tuple[QRectF, HeatmapDay]] = []
        month_marks: list[tuple[float, str]] = []
        seen_month: tuple[int, int] | None = None
        last_label_x = -100.0

        for i, item in enumerate(days):
            slot = first_row + i
            col = slot // 7
            row = slot % 7
            x = origin_x + col * (cell + gap)
            y = top_pad + row * (cell + gap)
            rects.append((QRectF(x, y, cell, cell), item))

            ym = (item.day.year, item.day.month)
            if ym != seen_month and (item.day.day <= 7 or i == 0):
                if x - last_label_x >= 34.0:
                    month_marks.append((x, self._month_labels[item.day.month - 1]))
                    last_label_x = x
                seen_month = ym

        grid_bottom = top_pad + 7.0 * cell + 6.0 * gap
        return rects, month_marks, origin_x, top_pad, cell + gap, grid_bottom

    def month_labels_rendered(self) -> list[str]:
        """Retorna os rótulos de mês posicionados na grade atual."""
        _rects, month_marks, *_ = self._compute_layout()
        return [label for _x, label in month_marks]

    def legend_rect(self) -> QRectF:
        """Retorna o retângulo ocupado pela linha de legenda `Less ... More`."""
        rects, _marks, origin_x, _top_pad, _step, grid_bottom = self._compute_layout()
        if not rects:
            return QRectF()
        label_font = create_ui_font(8.2)
        fm = QFontMetrics(label_font)
        sq = 10.0
        sq_gap = 3.0
        more_w = float(fm.horizontalAdvance(self._legend_more))
        less_w = float(fm.horizontalAdvance(self._legend_less))
        boxes_w = 5 * sq + 4 * sq_gap
        total_w = less_w + 6.0 + boxes_w + 6.0 + more_w + 4.0
        right_edge = rects[-1][0].right()
        x = max(origin_x, right_edge - total_w)
        legend_y = grid_bottom + 10.0
        legend_h = max(16.0, float(fm.height()) + 2.0)
        return QRectF(x, legend_y, total_w, legend_h)

    def cell_rect_for_date(self, target: date) -> QRectF | None:
        rects, *_ = self._compute_layout()
        for rect, item in rects:
            if item.day == target:
                return rect
        return None

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        c = self._colors
        rects, month_marks, origin_x, top_pad, step, grid_bottom = self._compute_layout()
        self._cell_rects = rects

        label_font = create_ui_font(8.2)
        painter.setFont(label_font)
        painter.setPen(c.muted)

        # Cabeçalho de meses
        for mx, label in month_marks:
            painter.drawText(
                QRectF(mx, 0.0, 40.0, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

        # Rótulos dos dias da semana (Seg=1, Qua=3, Sex=5)
        if step > 0.0:
            for row_idx, text in zip((1, 3, 5), self._weekday_labels, strict=True):
                ry = top_pad + row_idx * step
                painter.drawText(
                    QRectF(0.0, ry - 1.0, max(26.0, origin_x - 8.0), step),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    text,
                )

        # Células do heatmap
        for idx, (rect, item) in enumerate(rects):
            lvl = max(0, min(4, self._level_for_day(item)))
            fill = c.heatmap_levels[lvl]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawPath(_rounded_rect_path(rect, 2.8))

            if idx == self._hovered_idx:
                pen = QPen(c.hover_ring, 1.3)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(_rounded_rect_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), 2.8))

        # Legenda discreta no rodapé direito com folga vertical garantida
        if rects:
            leg_rect = self.legend_rect()
            sq = 10.0
            sq_gap = 3.0
            fm = QFontMetrics(label_font)
            less_w = float(fm.horizontalAdvance(self._legend_less))
            more_w = float(fm.horizontalAdvance(self._legend_more))
            x = leg_rect.left()
            text_y = leg_rect.top()
            text_h = leg_rect.height()
            sq_y = text_y + max(0.0, (text_h - sq) * 0.5)

            painter.setPen(c.muted)
            painter.drawText(
                QRectF(x, text_y, less_w + 2.0, text_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._legend_less,
            )
            x += less_w + 6.0
            painter.setPen(Qt.PenStyle.NoPen)
            for lvl_color in c.heatmap_levels:
                painter.setBrush(lvl_color)
                painter.drawPath(_rounded_rect_path(QRectF(x, sq_y, sq, sq), 2.2))
                x += sq + sq_gap
            x += 3.0
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(x, text_y, more_w + 4.0, text_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._legend_more,
            )

    def _current_cell_rects(self) -> list[tuple[QRectF, HeatmapDay]]:
        if not self._cell_rects:
            self._cell_rects, *_ = self._compute_layout()
        return self._cell_rects

    def day_at(self, pos: QPointF) -> HeatmapDay | None:
        idx = self._hit_index(pos)
        if idx < 0:
            return None
        return self._current_cell_rects()[idx][1]

    def level_for_date(self, target: date) -> int:
        for item in self._series.days:
            if item.day == target:
                return max(0, min(4, self._level_for_day(item)))
        return 0

    def _hit_index(self, pos: QPointF) -> int:
        rects = self._current_cell_rects()
        for idx, (rect, _item) in enumerate(rects):
            if rect.contains(pos):
                return idx
        return -1

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        idx = self._hit_index(event.position())
        if idx != self._hovered_idx:
            self._hovered_idx = idx
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor
            )
            self.update()
        if idx >= 0:
            _, day_item = self._current_cell_rects()[idx]
            _show_compact_tooltip(
                event.globalPosition().toPoint(),
                self.tooltip_for_day(day_item),
                self._palette,
            )
        else:
            _hide_compact_tooltip()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hovered_idx != -1:
            self._hovered_idx = -1
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        _hide_compact_tooltip()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._hit_index(event.position())
            if idx >= 0:
                _, day_item = self._current_cell_rects()[idx]
                _hide_compact_tooltip()
                self.day_clicked.emit(day_item.day)
                event.accept()
                return
        super().mousePressEvent(event)


class SubjectBarsWidget(QWidget):
    """Barras horizontais minimalistas de tempo focado por pasta/matéria."""

    _ROW_HEIGHT = 34
    _MAX_ROWS = 8

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SubjectBarsWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._items: list[SubjectStat] = []
        self._general_label: str = "General"
        self._empty_text: str = "No focus sessions in this period."

    def set_data(self, items: list[SubjectStat] | tuple[SubjectStat, ...]) -> None:
        self._items = list(items)[: self._MAX_ROWS]
        self.updateGeometry()
        self.update()

    def set_labels(self, *, general_label: str | None = None, empty_text: str | None = None) -> None:
        if general_label is not None:
            self._general_label = general_label
        if empty_text is not None:
            self._empty_text = empty_text
        self.update()

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        if not self._items:
            return QSize(260, 32)
        return QSize(260, len(self._items) * self._ROW_HEIGHT + 4)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._colors

        if not self._items:
            painter.setFont(create_ui_font(8.8))
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(0.0, 0.0, float(self.width()), float(self.height())),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._empty_text,
            )
            return

        w = max(80.0, float(self.width()))
        name_font = create_ui_font(9.2)
        meta_font = create_mono_font(8.4)
        name_fm = QFontMetrics(name_font)
        meta_fm = QFontMetrics(meta_font)
        max_mins = max(1, max(item.focus_minutes for item in self._items))

        for idx, item in enumerate(self._items):
            y = float(idx * self._ROW_HEIGHT)
            display_name = self._general_label if item.is_general else item.subject
            meta_str = f"{format_focus_duration(item.focus_minutes)} · {round(item.percent)}%"
            meta_w = float(meta_fm.horizontalAdvance(meta_str)) + 8.0
            name_w = max(40.0, w - meta_w - 8.0)
            elided = name_fm.elidedText(display_name, Qt.TextElideMode.ElideRight, int(name_w))

            painter.setFont(name_font)
            painter.setPen(c.text)
            painter.drawText(
                QRectF(0.0, y, name_w, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided,
            )

            painter.setFont(meta_font)
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(w - meta_w, y, meta_w, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                meta_str,
            )

            bar_y = y + 22.0
            bar_h = 6.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(c.bar_track)
            painter.drawPath(_rounded_rect_path(QRectF(0.0, bar_y, w, bar_h), 3.0))

            fill_w = max(4.0, w * (item.focus_minutes / max_mins))
            painter.setBrush(c.bar_fill if idx == 0 else c.bar_fill_muted)
            painter.drawPath(_rounded_rect_path(QRectF(0.0, bar_y, fill_w, bar_h), 3.0))


class DeckMasteryWidget(QWidget):
    """Linhas limpas por baralho com taxa de acerto, barra segmentada e pendências."""

    _ROW_HEIGHT = 46
    _LEGEND_HEIGHT = 24
    _MAX_ROWS = 8

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DeckMasteryWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._items: list[DeckMasteryStat] = []
        self._empty_text: str = "No flashcard decks yet."
        self._due_suffix: str = "due"
        self._stage_labels: tuple[str, str, str, str] = ("Mastered", "Review", "Learning", "New")
        self._row_rects: list[tuple[QRectF, DeckMasteryStat]] = []

    def set_data(self, items: list[DeckMasteryStat] | tuple[DeckMasteryStat, ...]) -> None:
        self._items = list(items)[: self._MAX_ROWS]
        self.updateGeometry()
        self.update()

    def set_labels(
        self,
        *,
        empty_text: str | None = None,
        due_suffix: str | None = None,
        stage_labels: tuple[str, str, str, str] | None = None,
    ) -> None:
        if empty_text is not None:
            self._empty_text = empty_text
        if due_suffix is not None:
            self._due_suffix = due_suffix
        if stage_labels is not None and len(stage_labels) == 4:
            self._stage_labels = stage_labels
        self.update()

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        if not self._items:
            return QSize(260, 36)
        return QSize(260, self._LEGEND_HEIGHT + len(self._items) * self._ROW_HEIGHT + 4)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._colors
        self._row_rects = []

        if not self._items:
            painter.setFont(create_ui_font(8.8))
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(0.0, 0.0, float(self.width()), float(self.height())),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._empty_text,
            )
            return

        w = max(80.0, float(self.width()))

        # Legenda discreta de estágios no topo
        leg_font = create_ui_font(8.0)
        leg_fm = QFontMetrics(leg_font)
        painter.setFont(leg_font)
        lx = 0.0
        stage_colors = (c.mastered_fill, c.review_fill, c.learning_fill, c.new_fill)
        for color, lbl in zip(stage_colors, self._stage_labels, strict=True):
            lw = float(leg_fm.horizontalAdvance(lbl))
            if lx + 12.0 + lw > w:
                break
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QRectF(lx, 6.0, 6.5, 6.5))
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(lx + 10.0, 0.0, lw + 4.0, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                lbl,
            )
            lx += 10.0 + lw + 14.0

        name_font = create_ui_font(9.2)
        meta_font = create_mono_font(8.4)
        name_fm = QFontMetrics(name_font)
        meta_fm = QFontMetrics(meta_font)

        # Largura tabular consistente para a coluna de pendências e taxa de acerto
        due_col_w = max(
            float(meta_fm.horizontalAdvance(f"{item.due_today} {self._due_suffix}"))
            for item in self._items
        ) + 6.0
        acc_col_w = float(meta_fm.horizontalAdvance("100%")) + 6.0
        meta_total_w = acc_col_w + 12.0 + due_col_w

        for idx, item in enumerate(self._items):
            y = float(self._LEGEND_HEIGHT + idx * self._ROW_HEIGHT)
            row_rect = QRectF(0.0, y, w, float(self._ROW_HEIGHT))
            self._row_rects.append((row_rect, item))

            acc_str = f"{round(item.accuracy)}%" if item.accuracy is not None else "—"
            due_str = f"{item.due_today} {self._due_suffix}"
            name_w = max(40.0, w - meta_total_w - 10.0)
            elided = name_fm.elidedText(item.deck_name, Qt.TextElideMode.ElideRight, int(name_w))

            painter.setFont(name_font)
            painter.setPen(c.text)
            painter.drawText(
                QRectF(0.0, y + 3.0, name_w, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided,
            )

            painter.setFont(meta_font)
            painter.setPen(c.text_strong if item.accuracy is not None else c.muted)
            painter.drawText(
                QRectF(w - meta_total_w, y + 3.0, acc_col_w, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                acc_str,
            )

            painter.setPen(c.text if item.due_today > 0 else c.muted)
            painter.drawText(
                QRectF(w - due_col_w, y + 3.0, due_col_w, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                due_str,
            )

            # Barra segmentada mais legível (7px com cantos arredondados)
            bar_y = y + 27.0
            bar_h = 7.0
            track_rect = QRectF(0.0, bar_y, w, bar_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(c.bar_track)
            painter.drawPath(_rounded_rect_path(track_rect, 3.5))

            if item.total_cards > 0:
                painter.save()
                painter.setClipPath(_rounded_rect_path(track_rect, 3.5))
                segments = (
                    (item.mastered_count, c.mastered_fill),
                    (item.review_count, c.review_fill),
                    (item.learning_count, c.learning_fill),
                    (item.new_count, c.new_fill),
                )
                sx = 0.0
                for count, seg_color in segments:
                    if count <= 0:
                        continue
                    seg_w = w * (count / item.total_cards)
                    painter.setBrush(seg_color)
                    painter.drawRect(QRectF(sx, bar_y, seg_w + 0.5, bar_h))
                    sx += seg_w
                painter.restore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        matched = False
        for rect, item in self._row_rects:
            if rect.contains(pos):
                acc = f"{item.accuracy:.0f}%" if item.accuracy is not None else "—"
                tip = (
                    f"{item.deck_name} ({acc}) — "
                    f"{self._stage_labels[0]}: {item.mastered_count} · "
                    f"{self._stage_labels[1]}: {item.review_count} · "
                    f"{self._stage_labels[2]}: {item.learning_count} · "
                    f"{self._stage_labels[3]}: {item.new_count}"
                )
                _show_compact_tooltip(event.globalPosition().toPoint(), tip, self._palette)
                matched = True
                break
        if not matched:
            _hide_compact_tooltip()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        _hide_compact_tooltip()
        super().leaveEvent(event)


class ForecastChartWidget(QWidget):
    """Gráfico de barras verticais compacto para previsão de pendências (7/14 dias)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ForecastChartWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._days: list[ForecastDay] = []
        self._hovered_idx: int = -1
        self._bar_rects: list[tuple[QRectF, ForecastDay]] = []

        self._today_label: str = "Today"
        self._overdue_label: str = "Overdue"
        self._empty_text: str = "No pending reviews scheduled."
        self._weekday_short: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

    def set_data(self, days: list[ForecastDay] | tuple[ForecastDay, ...]) -> None:
        self._days = list(days)
        self._hovered_idx = -1
        self.update()

    def set_labels(
        self,
        *,
        today_label: str | None = None,
        overdue_label: str | None = None,
        empty_text: str | None = None,
        weekday_short: tuple[str, ...] | None = None,
    ) -> None:
        if today_label is not None:
            self._today_label = today_label
        if overdue_label is not None:
            self._overdue_label = overdue_label
        if empty_text is not None:
            self._empty_text = empty_text
        if weekday_short is not None and len(weekday_short) == 7:
            self._weekday_short = weekday_short
        self.update()

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(320, 186)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 176)

    def tooltip_for_day(self, item: ForecastDay) -> str:
        header = (
            f"{self._today_label} ({item.day.strftime('%d/%m')})"
            if item.offset_days == 0
            else item.day.strftime("%d/%m")
        )
        lines = [f"{header}: {item.total_count}"]
        if item.overdue_count > 0:
            lines.append(f"{self._overdue_label}: {item.overdue_count}")
        for deck_name, count in item.by_deck[:3]:
            lines.append(f"• {deck_name}: {count}")
        return "\n".join(lines)

    def baseline_y(self) -> float:
        """Retorna a coordenada Y da linha de base (0) do gráfico de previsão."""
        has_overdue = bool(self._days) and self._days[0].overdue_count > 0
        top_pad = 24.0 if has_overdue else 18.0
        bottom_pad = 24.0
        chart_h = max(40.0, float(self.height()) - top_pad - bottom_pad)
        return top_pad + chart_h

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._colors
        self._bar_rects = []

        w = float(self.width())
        h = float(self.height())
        if not self._days or all(d.total_count == 0 for d in self._days):
            painter.setFont(create_ui_font(8.8))
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(0.0, 0.0, w, h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._empty_text,
            )
            return

        has_overdue = self._days[0].overdue_count > 0
        top_pad = 24.0 if has_overdue else 18.0
        bottom_pad = 24.0
        side_pad = 4.0
        chart_h = max(40.0, h - top_pad - bottom_pad)
        chart_w = max(60.0, w - 2.0 * side_pad)
        baseline_y = top_pad + chart_h

        # Legenda discreta de "Atrasados" no topo direito quando existir
        if has_overdue:
            leg_font = create_ui_font(8.0)
            leg_fm = QFontMetrics(leg_font)
            leg_text = f"{self._overdue_label} ({self._days[0].overdue_count})"
            lw = float(leg_fm.horizontalAdvance(leg_text))
            lx = max(side_pad, w - side_pad - lw - 12.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(c.overdue_fill)
            painter.drawEllipse(QRectF(lx, 4.0, 6.0, 6.0))
            painter.setFont(leg_font)
            painter.setPen(c.muted)
            painter.drawText(
                QRectF(lx + 9.0, 0.0, lw + 4.0, 14.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                leg_text,
            )

        # Linha de base hairline 1px nítida (ancora também dias com 0 cards)
        base_pen = QPen(c.border, 1.0)
        painter.setPen(base_pen)
        painter.drawLine(QPointF(side_pad, baseline_y), QPointF(w - side_pad, baseline_y))

        n = len(self._days)
        max_total = max(1, max(d.total_count for d in self._days))
        slot_w = chart_w / n
        bar_w = max(9.0, min(26.0, slot_w * 0.54))
        num_font = create_mono_font(7.8)
        axis_font = create_ui_font(7.8)
        label_step = 2 if (n > 8 and slot_w < 34.0) else 1
        soft_num_color = QColor(c.muted)
        soft_num_color.setAlpha(200)

        for idx, item in enumerate(self._days):
            cx = side_pad + slot_w * (idx + 0.5)
            bx = cx - bar_w * 0.5
            total = item.total_count
            bar_h = (chart_h - 16.0) * (total / max_total) if total > 0 else 0.0
            if total > 0:
                bar_h = max(4.0, bar_h)

            hit_rect = QRectF(side_pad + slot_w * idx, top_pad, slot_w, chart_h + bottom_pad)
            self._bar_rects.append((hit_rect, item))

            if idx == self._hovered_idx:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(c.bar_track)
                painter.drawPath(
                    _rounded_rect_path(QRectF(bx - 3.0, top_pad, bar_w + 6.0, chart_h), 3.0)
                )

            if total > 0:
                full_rect = QRectF(bx, baseline_y - bar_h, bar_w, bar_h)
                painter.save()
                painter.setClipPath(_rounded_rect_path(full_rect, 3.0))
                painter.setPen(Qt.PenStyle.NoPen)
                if item.offset_days == 0 and item.overdue_count > 0:
                    over_h = bar_h * (item.overdue_count / total)
                    due_h = max(0.0, bar_h - over_h)
                    if due_h > 0.0:
                        painter.setBrush(c.bar_fill)
                        painter.drawRect(QRectF(bx, baseline_y - bar_h, bar_w, due_h + 0.5))
                    painter.setBrush(c.overdue_fill)
                    painter.drawRect(QRectF(bx, baseline_y - over_h, bar_w, over_h + 0.5))
                else:
                    painter.setBrush(c.bar_fill if item.offset_days == 0 else c.bar_fill_muted)
                    painter.drawRect(full_rect)
                painter.restore()

                # Número no topo quando couber (contraste suave)
                if slot_w >= 20.0:
                    painter.setFont(num_font)
                    painter.setPen(c.text if item.offset_days == 0 else soft_num_color)
                    painter.drawText(
                        QRectF(cx - slot_w * 0.5, baseline_y - bar_h - 15.0, slot_w, 13.0),
                        Qt.AlignmentFlag.AlignCenter,
                        str(total),
                    )
            else:
                # Ancoragem sutil na linha de base para dias com 0 cards
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(c.bar_track)
                painter.drawRect(QRectF(bx, baseline_y - 2.0, bar_w, 2.0))

            # Rótulo do eixo X
            if idx == 0 or idx % label_step == 0:
                if item.offset_days == 0:
                    axis_text = self._today_label
                elif n <= 7:
                    axis_text = self._weekday_short[item.day.weekday()]
                else:
                    axis_text = item.day.strftime("%d/%m")
                painter.setFont(axis_font)
                painter.setPen(c.text if item.offset_days == 0 else c.muted)
                if item.offset_days == 0:
                    f = QFont(axis_font)
                    f.setWeight(QFont.Weight.DemiBold)
                    painter.setFont(f)
                painter.drawText(
                    QRectF(cx - max(slot_w * 0.65, 20.0), baseline_y + 4.0, max(slot_w * 1.3, 40.0), 16.0),
                    Qt.AlignmentFlag.AlignCenter,
                    axis_text,
                )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        hit = -1
        for idx, (rect, _item) in enumerate(self._bar_rects):
            if rect.contains(pos):
                hit = idx
                break
        if hit != self._hovered_idx:
            self._hovered_idx = hit
            self.update()
        if hit >= 0:
            _, item = self._bar_rects[hit]
            _show_compact_tooltip(
                event.globalPosition().toPoint(),
                self.tooltip_for_day(item),
                self._palette,
            )
        else:
            _hide_compact_tooltip()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hovered_idx != -1:
            self._hovered_idx = -1
            self.update()
        _hide_compact_tooltip()
        super().leaveEvent(event)
