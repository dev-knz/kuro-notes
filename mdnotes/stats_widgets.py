"""Widgets nativos `QPainter` minimalistas para estatísticas e heatmap de estudo.

Zero dependências externas (sem matplotlib/pyqtgraph), com suporte a HiDPI nativo
e harmonia nos 3 temas do Kuro Notes (`light`, `dark` e `blue`).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QFontMetricsF,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from .pomodoro_log import format_focus_duration
from .study_stats import (
    DeckMasteryStat,
    ForecastDay,
    HeatmapDay,
    HeatmapSeries,
    SubjectStat,
    WeeklyConsistency,
    WeeklyDay,
    allocate_integer_percentages,
)
from .theme import BLUE, LIGHT, PALETTES, Palette, create_mono_font, create_ui_font, is_dark_theme
from .tooltip import get_tooltip_controller, hide_global_tooltip

METRIC_COMBINED = "combined"
METRIC_FOCUS = "focus"
METRIC_REVIEWS = "reviews"


def _show_compact_tooltip(global_pos: QPoint, text: str, palette: Palette) -> None:
    ctrl = get_tooltip_controller()
    if ctrl is not None:
        ctrl.show_tooltip(global_pos, text, palette=palette)


def _hide_compact_tooltip() -> None:
    hide_global_tooltip()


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
    gauge_tick_minor: QColor
    gauge_tick_major: QColor
    gauge_label: QColor
    gauge_target: QColor


def stats_colors(palette: Palette | None) -> StatsPalette:
    """Gera cores discretas e harmônicas para os 3 temas (`blue`, `dark`, `light`)."""
    p = palette or PALETTES[LIGHT]
    is_blue = p.name == BLUE
    is_dark = is_dark_theme(p)

    if is_blue:
        levels = (
            QColor("#2A4469"),
            QColor("#355B8D"),
            QColor("#4879B5"),
            QColor("#6299D6"),
            QColor("#85BFF7"),
        )
        return StatsPalette(
            heatmap_levels=levels,
            bar_fill=QColor("#6CA8E3"),
            bar_fill_muted=QColor("#4A77A8"),
            bar_track=QColor(190, 216, 248, 32),
            overdue_fill=QColor("#CE867B"),
            mastered_fill=QColor("#6E9E8B"),
            review_fill=QColor("#6898C9"),
            learning_fill=QColor("#BDA06E"),
            new_fill=QColor(190, 216, 248, 48),
            text=QColor(p.text),
            text_strong=QColor(p.text_strong),
            muted=QColor(p.muted),
            border=QColor(190, 216, 248, 52),
            hover_ring=QColor("#A8CEF7"),
            gauge_tick_minor=QColor("#6282AA"),
            gauge_tick_major=QColor("#A9C2E0"),
            gauge_label=QColor("#B9CDE8"),
            gauge_target=QColor("#7DB8F2"),
        )

    if is_dark:
        levels = (
            QColor("#2F3542"),
            QColor("#384D64"),
            QColor("#4B6A8B"),
            QColor("#628AB3"),
            QColor("#82B0DC"),
        )
        return StatsPalette(
            heatmap_levels=levels,
            bar_fill=QColor("#6D8FB3"),
            bar_fill_muted=QColor("#4D6580"),
            bar_track=QColor(255, 255, 255, 22),
            overdue_fill=QColor("#C97B70"),
            mastered_fill=QColor("#67917D"),
            review_fill=QColor("#6A8BAE"),
            learning_fill=QColor("#B69765"),
            new_fill=QColor(255, 255, 255, 38),
            text=QColor(p.text),
            text_strong=QColor(p.text_strong),
            muted=QColor(p.muted),
            border=QColor(255, 255, 255, 40),
            hover_ring=QColor("#9FB8D4"),
            gauge_tick_minor=QColor("#616B7D"),
            gauge_tick_major=QColor("#A1ABB9"),
            gauge_label=QColor("#B0BAC9"),
            gauge_target=QColor("#7FA5CC"),
        )

    # Claro (LIGHT)
    levels = (
        QColor("#E2DED4"),
        QColor("#CCE0EE"),
        QColor("#97BAD2"),
        QColor("#5A8CB1"),
        QColor("#2B5B84"),
    )
    return StatsPalette(
        heatmap_levels=levels,
        bar_fill=QColor("#3E6E96"),
        bar_fill_muted=QColor("#7BA0BE"),
        bar_track=QColor(28, 28, 26, 22),
        overdue_fill=QColor("#B86D5B"),
        mastered_fill=QColor("#5C8773"),
        review_fill=QColor("#4A7499"),
        learning_fill=QColor("#B3925B"),
        new_fill=QColor(28, 28, 26, 36),
        text=QColor(p.text),
        text_strong=QColor(p.text_strong),
        muted=QColor(p.muted),
        border=QColor(28, 28, 26, 40),
        hover_ring=QColor("#2B5B84"),
        gauge_tick_minor=QColor("#8E8C84"),
        gauge_tick_major=QColor("#54534E"),
        gauge_label=QColor("#4D4C47"),
        gauge_target=QColor("#2B5B84"),
    )


def _rounded_rect_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    r = min(radius, rect.width() * 0.5, rect.height() * 0.5)
    path.addRoundedRect(rect, r, r)
    return path


EDITORIAL_SERIF_FAMILIES: tuple[str, ...] = (
    "Instrument Serif",
    "Cormorant Garamond",
    "Newsreader",
    "Lora",
    "Playfair Display",
    "EB Garamond",
    "Georgia",
    "Cambria",
    "Palatino Linotype",
    "Liberation Serif",
    "Noto Serif",
    "DejaVu Serif",
    "Times New Roman",
)


def resolve_editorial_serif_family() -> str:
    """Resolve a primeira família serifada real disponível via QFontDatabase."""
    try:
        available = set(QFontDatabase.families())
    except Exception:
        available = set()
    for fam in EDITORIAL_SERIF_FAMILIES:
        if fam in available:
            return fam
    return "Georgia"


def create_editorial_serif_font(point_size: float = 23.0) -> QFont:
    """Cria fonte serifada itálica real com fallback multiplataforma (Linux/Windows)."""
    font = QFont(resolve_editorial_serif_family())
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setWeight(QFont.Weight.Normal)
    font.setItalic(True)
    font.setPointSizeF(point_size)
    return font


def create_editorial_straight_serif_font(pixel_size: int = 28) -> QFont:
    """Cria fonte serifada reta editorial segura (Linux/Windows offscreen) compartilhada."""
    font = QFont(resolve_editorial_serif_family())
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setWeight(QFont.Weight.Normal)
    font.setItalic(False)
    font.setPixelSize(pixel_size)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


class HeroReadinessTitleWidget(QWidget):
    """Pinta o numeral herói em serifa reta leve e a palavra editorial reta em azul-ardósia na mesma baseline."""

    _GAP_PX = 14.0
    _TOP_PAD = 0.0
    _BOTTOM_PAD = 1.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeroReadinessTitleWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._value_text: str = "—"
        self._word_text: str = ""

        # Numeral herói: serifa reta editorial leve (Normal 400, estritamente sem itálico)
        self._value_font: QFont = create_editorial_straight_serif_font(74)
        self._value_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -1.6)

        # Palavra editorial ('recall' / 'acerto'): serifa reta menor em azul-ardósia suave
        self._word_font: QFont = create_editorial_straight_serif_font(28)

    def set_readiness(self, value_text: str, word_text: str) -> None:
        changed = (value_text != self._value_text) or (word_text != self._word_text)
        self._value_text = value_text
        self._word_text = word_text
        if changed:
            self.updateGeometry()
            self.update()

    def set_value_text(self, text: str) -> None:
        if text != self._value_text:
            self._value_text = text
            self.updateGeometry()
            self.update()

    def set_word_text(self, text: str) -> None:
        if text != self._word_text:
            self._word_text = text
            self.updateGeometry()
            self.update()

    def value_text(self) -> str:
        return self._value_text

    def word_text(self) -> str:
        return self._word_text

    def value_font(self) -> QFont:
        return QFont(self._value_font)

    def word_font(self) -> QFont:
        return QFont(self._word_font)

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def _value_color(self) -> QColor:
        p = self._palette
        if p.name == BLUE:
            return QColor("#E8F1FC")
        if is_dark_theme(p):
            return QColor("#E4EBF3")
        return QColor("#222B35")

    def _word_color(self) -> QColor:
        p = self._palette
        if p.name == BLUE:
            return QColor("#7DB8F2")
        if is_dark_theme(p):
            return QColor("#88ACD0")
        return QColor("#4A6D8C")

    def layout_metrics(self) -> tuple[float, float, float, float, float, float]:
        """Retorna `(val_x, val_adv, word_x, word_adv, baseline_y, total_h)` em coordenadas lógicas."""
        fm_val = QFontMetricsF(self._value_font)
        fm_word = QFontMetricsF(self._word_font)
        ascent = max(fm_val.ascent(), fm_word.ascent())
        descent = max(fm_word.descent() + 2.0, fm_val.descent() * 0.45)
        baseline_y = self._TOP_PAD + ascent
        val_x = 0.0
        val_adv = fm_val.horizontalAdvance(self._value_text)
        word_x = val_x + val_adv + self._GAP_PX
        word_adv = fm_word.horizontalAdvance(self._word_text)
        total_h = baseline_y + descent + self._BOTTOM_PAD
        return val_x, val_adv, word_x, word_adv, baseline_y, total_h

    def baseline_positions(self) -> tuple[float, float]:
        """Retorna `(val_baseline_y, word_baseline_y)` — ambos exatamente iguais."""
        _, _, _, _, baseline_y, _ = self.layout_metrics()
        return baseline_y, baseline_y

    def value_word_gap(self) -> float:
        val_x, val_adv, word_x, *_ = self.layout_metrics()
        return word_x - (val_x + val_adv)

    def sizeHint(self) -> QSize:
        _val_x, _val_adv, word_x, word_adv, _base_y, total_h = self.layout_metrics()
        total_w = max(120, int(math.ceil(word_x + word_adv + 8.0)))
        return QSize(total_w, max(64, int(math.ceil(total_h))))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        val_x, _val_adv, word_x, _word_adv, baseline_y, _total_h = self.layout_metrics()

        painter.setFont(self._value_font)
        painter.setPen(self._value_color())
        painter.drawText(QPointF(val_x, baseline_y), self._value_text)

        if self._word_text:
            painter.setFont(self._word_font)
            painter.setPen(self._word_color())
            painter.drawText(QPointF(word_x, baseline_y), self._word_text)


class ReadinessGaugeWidget(QWidget):
    """Régua horizontal minimalista de prontidão (50%–100%) com pino no valor real."""

    MIN_PCT = 50.0
    MAX_PCT = 100.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ReadinessGaugeWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._accuracy_pct: float | None = None
        self._target_pct: int = 90
        self._tooltip_formatter: Callable[[float | None, int], str] | None = None

    def set_value(self, accuracy_pct: float | None, target_pct: int = 90) -> None:
        self._accuracy_pct = accuracy_pct
        self._target_pct = max(50, min(100, int(target_pct)))
        self.update()

    def set_tooltip_formatter(self, formatter: Callable[[float | None, int], str] | None) -> None:
        self._tooltip_formatter = formatter

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(380, 44)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 42)

    def _x_for_pct(self, pct: float) -> float:
        pad = 12.0
        usable = max(40.0, float(self.width()) - 2.0 * pad)
        clamped = max(self.MIN_PCT, min(self.MAX_PCT, float(pct)))
        ratio = (clamped - self.MIN_PCT) / (self.MAX_PCT - self.MIN_PCT)
        return pad + ratio * usable

    def pin_x(self) -> float | None:
        """Retorna a coordenada X do pino de acerto real (ou None quando vazio)."""
        if self._accuracy_pct is None:
            return None
        return self._x_for_pct(self._accuracy_pct)

    def scale_labels(self) -> list[str]:
        """Retorna os rótulos reais da régua (50%–100%)."""
        return [f"{pct}%" for pct in range(50, 101, 10)]

    def tooltip_text(self) -> str:
        if self._tooltip_formatter is not None:
            return self._tooltip_formatter(self._accuracy_pct, self._target_pct)
        acc = f"{round(self._accuracy_pct)}%" if self._accuracy_pct is not None else "—"
        return f"Accuracy: {acc} · Target: {self._target_pct}%"

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._colors

        if self._accuracy_pct is None:
            painter.setOpacity(0.78)

        base_y = 24.0
        font = create_ui_font(7.8)
        fm = QFontMetrics(font)

        # 51 ticks de 50% a 100% com contraste real nos 3 temas
        for pct in range(50, 101):
            x = self._x_for_pct(float(pct))
            is_target = pct == self._target_pct
            is_major = pct % 10 == 0
            is_mid = pct % 5 == 0

            if is_major:
                tick_h = 14.0
            elif is_mid:
                tick_h = 10.0
            else:
                tick_h = 6.5

            if is_target:
                pen_color = QColor(c.gauge_target)
                pen_w = 1.6
            elif is_major:
                pen_color = QColor(c.gauge_tick_major)
                pen_w = 1.35
            elif is_mid:
                pen_color = QColor(c.gauge_tick_major)
                pen_w = 1.05
            else:
                pen_color = QColor(c.gauge_tick_minor)
                pen_w = 0.9

            painter.setPen(QPen(pen_color, pen_w))
            painter.drawLine(QPointF(x, base_y - tick_h), QPointF(x, base_y))

            if is_major:
                lbl = f"{pct}%"
                lw = float(fm.horizontalAdvance(lbl))
                painter.setFont(font)
                painter.setPen(c.gauge_target if is_target else c.gauge_label)
                painter.drawText(
                    QRectF(x - lw * 0.5 - 2.0, base_y + 5.0, lw + 4.0, 15.0),
                    Qt.AlignmentFlag.AlignCenter,
                    lbl,
                )

        # Pino vertical azul-ardósia com bolinha na ponta para o valor real
        px = self.pin_x()
        if px is not None:
            pin_top = 5.0
            pin_col = QColor(c.gauge_target)
            painter.setPen(QPen(pin_col, 1.9))
            painter.drawLine(QPointF(px, pin_top + 3.5), QPointF(px, base_y + 1.0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(pin_col)
            painter.drawEllipse(QPointF(px, pin_top + 3.0), 3.4, 3.4)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        _show_compact_tooltip(event.globalPosition().toPoint(), self.tooltip_text(), self._palette)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        _hide_compact_tooltip()
        super().leaveEvent(event)


class WeeklyConsistencyWidget(QWidget):
    """7 indicadores circulares leves (Seg–Dom) com check azul-ardósia e clique para o Calendário."""

    day_clicked = Signal(object)  # datetime.date

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WeeklyConsistencyWidget")
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._days: tuple[WeeklyDay, ...] = ()
        self._initials: tuple[str, ...] = ("m", "t", "w", "t", "f", "s", "s")
        self._pill_rects: list[tuple[QRectF, WeeklyDay]] = []
        self._hovered_idx: int = -1

    def set_data(self, weekly: WeeklyConsistency) -> None:
        self._days = weekly.days
        self._pill_rects = []
        self._hovered_idx = -1
        self.update()

    def set_weekday_initials(self, initials: tuple[str, ...]) -> None:
        if len(initials) == 7:
            self._initials = tuple(initials)
            self.update()

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(420, 48)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 46)

    def _compute_rects(self) -> list[tuple[QRectF, WeeklyDay]]:
        if not self._days:
            return []
        w = max(168.0, float(self.width()))
        n = len(self._days)
        slot_w = w / n
        diam = min(24.0, max(18.0, slot_w - 8.0))
        rects: list[tuple[QRectF, WeeklyDay]] = []
        for idx, item in enumerate(self._days):
            cx = slot_w * (idx + 0.5)
            rects.append((QRectF(cx - diam * 0.5, 2.0, diam, diam), item))
        return rects

    def pill_rect_for_index(self, idx: int) -> QRectF | None:
        rects = self._pill_rects if self._pill_rects else self._compute_rects()
        if 0 <= idx < len(rects):
            return rects[idx][0]
        return None

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._colors
        rects = self._compute_rects()
        self._pill_rects = rects
        if not rects:
            return

        lbl_font = create_ui_font(7.8)
        is_blue = self._palette.name == BLUE
        is_dark = is_dark_theme(self._palette)
        check_color = QColor("#0F1D30") if is_blue else (QColor("#11151C") if is_dark else QColor("#FFFFFF"))
        active_fill = QColor("#7DB8F2") if is_blue else (QColor("#7FA5CC") if is_dark else QColor("#3E6E96"))

        for idx, (rect, item) in enumerate(rects):
            circle_rect = rect.adjusted(0.75, 0.75, -0.75, -0.75)
            if item.active:
                fill = QColor(active_fill)
                if idx == self._hovered_idx:
                    fill = fill.lighter(108)
                painter.setPen(
                    QPen(c.hover_ring, 1.25) if item.is_today else Qt.PenStyle.NoPen
                )
                painter.setBrush(fill)
                painter.drawEllipse(circle_rect)

                # Checkmark fino arredondado centralizado no círculo
                cx = rect.center().x()
                cy = rect.center().y()
                chk_pen = QPen(
                    check_color,
                    1.55,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(chk_pen)
                painter.drawLine(QPointF(cx - 3.6, cy + 0.1), QPointF(cx - 1.0, cy + 2.7))
                painter.drawLine(QPointF(cx - 1.0, cy + 2.7), QPointF(cx + 3.8, cy - 2.7))
            else:
                fill = QColor(c.bar_track)
                fill.setAlpha(max(12, fill.alpha() // 2))
                if idx == self._hovered_idx:
                    fill.setAlpha(min(255, fill.alpha() + 26))
                ring_color = c.hover_ring if item.is_today else c.border
                painter.setPen(QPen(ring_color, 1.15 if item.is_today else 1.0))
                painter.setBrush(fill)
                painter.drawEllipse(circle_rect)

            # Inicial em caixa baixa abaixo do círculo
            painter.setFont(lbl_font)
            painter.setPen(c.text_strong if item.is_today else c.muted)
            init_txt = self._initials[item.weekday_index % 7]
            painter.drawText(
                QRectF(rect.x() - 4.0, rect.bottom() + 4.0, rect.width() + 8.0, 16.0),
                Qt.AlignmentFlag.AlignCenter,
                init_txt,
            )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        rects = self._pill_rects if self._pill_rects else self._compute_rects()
        hit = -1
        for idx, (rect, _item) in enumerate(rects):
            if rect.contains(pos):
                hit = idx
                break
        if hit != self._hovered_idx:
            self._hovered_idx = hit
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if hit >= 0 else Qt.CursorShape.ArrowCursor
            )
            self.update()
        if hit >= 0:
            _, item = rects[hit]
            mins = max(1, round(item.focus_seconds / 60.0)) if item.focus_seconds >= 30 else 0
            tip = f"{item.date.strftime('%Y-%m-%d')} — {format_focus_duration(mins)} · {item.cards_reviewed} cards"
            _show_compact_tooltip(event.globalPosition().toPoint(), tip, self._palette)
        else:
            _hide_compact_tooltip()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            rects = self._pill_rects if self._pill_rects else self._compute_rects()
            for rect, item in rects:
                if rect.contains(pos):
                    self.day_clicked.emit(item.date)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hovered_idx != -1:
            self._hovered_idx = -1
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        _hide_compact_tooltip()
        super().leaveEvent(event)


class StudyHeatmapWidget(QWidget):
    """Grade de atividade diária estilo contribuições desenhada via `QPainter`."""

    day_clicked = Signal(object)  # datetime.date

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudyHeatmapWidget")
        self.setMinimumWidth(0)
        self.setMinimumHeight(196)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._palette: Palette = PALETTES[LIGHT]
        self._colors: StatsPalette = stats_colors(self._palette)
        self._series: HeatmapSeries = HeatmapSeries(days=())
        self._metric: str = METRIC_COMBINED
        self._hovered_idx: int = -1
        self._cell_rects: list[tuple[QRectF, HeatmapDay]] = []

        self._weekday_labels: tuple[str, str, str] = ("M", "W", "F")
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
        return QSize(820, 198)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 196)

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

        # Alinha linhas com Segunda=0 .. Domingo=6 (mesma semana das 7 pílulas acima)
        first_row = days[0].day.weekday()
        total_slots = first_row + len(days)
        num_weeks = max(1, (total_slots + 6) // 7)

        left_pad = 14.0
        right_pad = 2.0
        top_pad = 18.0
        avail_w = max(80.0, float(self.width()) - left_pad - right_pad)

        gap = 4.0 if avail_w >= num_weeks * 16 else (3.0 if avail_w >= num_weeks * 12 else 2.0)
        cell = min(17.0, max(10.0, (avail_w - gap * (num_weeks - 1)) / num_weeks))
        origin_x = left_pad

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
            if ym != seen_month and (item.day.day <= 7 or (i == 0 and item.day.day <= 18)):
                if x - last_label_x >= 26.0:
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
        legend_y = grid_bottom + 8.0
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

        # Rótulos dos dias da semana (Seg=0, Qua=2, Sex=4)
        if step > 0.0:
            label_w = max(12.0, origin_x - 4.0)
            for row_idx, text in zip((0, 2, 4), self._weekday_labels, strict=True):
                ry = top_pad + row_idx * step
                painter.drawText(
                    QRectF(0.0, ry - 1.0, label_w, step),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    text,
                )

        # Células do heatmap (quadrados maiores com cantos macios 4px)
        for idx, (rect, item) in enumerate(rects):
            lvl = max(0, min(4, self._level_for_day(item)))
            fill = c.heatmap_levels[lvl]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawPath(_rounded_rect_path(rect, 4.0))

            if idx == self._hovered_idx:
                pen = QPen(c.hover_ring, 1.3)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(_rounded_rect_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), 4.0))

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

    _ROW_HEIGHT = 30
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

    def displayed_percents(self) -> list[int]:
        """Retorna percentuais inteiros exibidos (soma exata 100 quando há dados)."""
        if not self._items:
            return []
        weights = [
            float(item.focus_seconds) if item.focus_seconds > 0 else max(0.0, float(item.percent))
            for item in self._items
        ]
        return allocate_integer_percentages(weights)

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
        percents = self.displayed_percents()

        for idx, item in enumerate(self._items):
            y = float(idx * self._ROW_HEIGHT)
            display_name = self._general_label if item.is_general else item.subject
            pct_val = percents[idx] if idx < len(percents) else round(item.percent)
            meta_str = f"{format_focus_duration(item.focus_minutes)} · {pct_val}%"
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

    _ROW_HEIGHT = 34
    _LEGEND_HEIGHT = 18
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
                QRectF(0.0, y + 1.0, name_w, 17.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided,
            )

            painter.setFont(meta_font)
            painter.setPen(c.text_strong if item.accuracy is not None else c.muted)
            painter.drawText(
                QRectF(w - meta_total_w, y + 1.0, acc_col_w, 17.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                acc_str,
            )

            painter.setPen(c.muted)
            painter.drawText(
                QRectF(w - due_col_w - 12.0, y + 1.0, 12.0, 17.0),
                Qt.AlignmentFlag.AlignCenter,
                "·",
            )

            painter.setPen(c.text if item.due_today > 0 else c.muted)
            painter.drawText(
                QRectF(w - due_col_w, y + 1.0, due_col_w, 17.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                due_str,
            )

            # Barra segmentada legível (7px com cantos arredondados)
            bar_y = y + 21.5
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
        self._date_formatter: Callable[[date], str] | None = None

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
        date_formatter: Callable[[date], str] | None = None,
    ) -> None:
        if today_label is not None:
            self._today_label = today_label
        if overdue_label is not None:
            self._overdue_label = overdue_label
        if empty_text is not None:
            self._empty_text = empty_text
        if weekday_short is not None and len(weekday_short) == 7:
            self._weekday_short = weekday_short
        if date_formatter is not None:
            self._date_formatter = date_formatter
        self.update()

    def _format_axis_date(self, day: date) -> str:
        if self._date_formatter is not None:
            return self._date_formatter(day)
        months_en = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        return f"{months_en[day.month - 1]} {day.day}"

    def _peak_index(self) -> int:
        if not self._days:
            return -1
        max_total = max((d.total_count for d in self._days), default=0)
        if max_total <= 0:
            return -1
        for i, d in enumerate(self._days):
            if d.total_count == max_total:
                return i
        return -1

    def _visible_axis_indices(self, slot_w: float) -> set[int]:
        n = len(self._days)
        if n == 0:
            return set()
        label_step = 2 if (n > 8 and slot_w < 46.0) else 1
        visible = {idx for idx in range(n) if idx == 0 or idx % label_step == 0}
        peak_idx = self._peak_index()
        if peak_idx > 0:
            visible.add(peak_idx)
            if label_step > 1:
                if peak_idx - 1 > 0:
                    visible.discard(peak_idx - 1)
                if peak_idx + 1 < n:
                    visible.discard(peak_idx + 1)
        return visible

    def axis_labels_rendered(self) -> list[str]:
        """Retorna os rótulos do eixo X que serão desenhados na largura atual."""
        n = len(self._days)
        if n == 0:
            return []
        side_pad = 4.0
        chart_w = max(60.0, float(self.width()) - 2.0 * side_pad)
        slot_w = chart_w / n
        visible = self._visible_axis_indices(slot_w)
        out: list[str] = []
        for idx, item in enumerate(self._days):
            if idx in visible:
                if item.offset_days == 0:
                    out.append(self._today_label)
                elif n <= 7:
                    out.append(self._weekday_short[item.day.weekday()])
                else:
                    out.append(self._format_axis_date(item.day))
        return out

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self._colors = stats_colors(palette)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(320, 172)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 166)

    def tooltip_for_day(self, item: ForecastDay) -> str:
        date_str = self._format_axis_date(item.day)
        header = (
            f"{self._today_label} ({date_str})"
            if item.offset_days == 0
            else date_str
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
        top_pad = 16.0 if has_overdue else 8.0
        bottom_pad = 22.0
        chart_h = max(40.0, float(self.height()) - top_pad - bottom_pad)
        return top_pad + chart_h

    def _scale_params(self) -> tuple[int, int, bool]:
        totals = [d.total_count for d in self._days if d.total_count > 0]
        if not totals:
            return 1, 0, False
        sorted_vals = sorted(totals, reverse=True)
        max_val = sorted_vals[0]
        second_val = sorted_vals[1] if len(sorted_vals) >= 2 else 0
        use_break = second_val > 0 and max_val >= 10 and max_val > 3 * second_val
        return max_val, second_val, use_break

    def has_axis_break(self) -> bool:
        """Retorna True quando há outlier comprimido para preservar legibilidade das demais barras."""
        return self._scale_params()[2]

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
        top_pad = 16.0 if has_overdue else 8.0
        bottom_pad = 22.0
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
        max_total, second_total, use_break = self._scale_params()
        peak_idx = -1
        for i, d in enumerate(self._days):
            if d.total_count == max_total and max_total > 0:
                peak_idx = i
                break

        slot_w = chart_w / n
        bar_w = max(9.0, min(26.0, slot_w * 0.54))
        num_font = create_mono_font(7.8)
        axis_font = create_ui_font(7.8)
        visible_axis = self._visible_axis_indices(slot_w)
        soft_num_color = QColor(c.muted)
        soft_num_color.setAlpha(205)
        max_bar_h = max(16.0, chart_h - 16.0)

        for idx, item in enumerate(self._days):
            cx = side_pad + slot_w * (idx + 0.5)
            bx = cx - bar_w * 0.5
            total = item.total_count
            is_outlier = use_break and total > second_total * 2
            if total <= 0:
                bar_h = 0.0
            elif use_break:
                if total <= second_total:
                    # Barras regulares ocupam até 62% da altura para ficarem legíveis
                    bar_h = max(5.0, (max_bar_h * 0.62) * (total / max(1, second_total)))
                else:
                    # Outlier comprimido entre 78% e 100% da altura
                    extra = (total - second_total) / max(1, max_total - second_total)
                    bar_h = max_bar_h * (0.78 + 0.22 * extra)
            else:
                bar_h = max(4.0, max_bar_h * (total / max(1, max_total)))

            hit_rect = QRectF(side_pad + slot_w * idx, top_pad, slot_w, chart_h + bottom_pad)
            self._bar_rects.append((hit_rect, item))

            if idx == self._hovered_idx:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(c.bar_track)
                painter.drawPath(
                    _rounded_rect_path(QRectF(bx - 3.0, top_pad, bar_w + 6.0, chart_h), 3.0)
                )

            is_accent_bar = item.offset_days == 0 or idx == peak_idx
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
                    painter.setBrush(c.bar_fill if is_accent_bar else c.bar_fill_muted)
                    painter.drawRect(full_rect)
                painter.restore()

                # Corte diagonal discreto na barra outlier quando escala está comprimida
                if is_outlier and bar_h >= 24.0:
                    cut_y = baseline_y - bar_h * 0.68
                    painter.save()
                    cut_pen = QPen(QColor(self._palette.editor_bg), 2.0)
                    painter.setPen(cut_pen)
                    painter.drawLine(QPointF(bx - 1.0, cut_y + 3.0), QPointF(bx + bar_w + 1.0, cut_y - 3.0))
                    painter.restore()

                # Número no topo quando couber (contraste suave)
                if slot_w >= 20.0:
                    painter.setFont(num_font)
                    painter.setPen(c.text if is_accent_bar else soft_num_color)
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
                if slot_w >= 22.0:
                    painter.setFont(num_font)
                    zero_col = QColor(c.muted)
                    zero_col.setAlpha(120)
                    painter.setPen(zero_col)
                    painter.drawText(
                        QRectF(cx - slot_w * 0.5, baseline_y - 15.0, slot_w, 13.0),
                        Qt.AlignmentFlag.AlignCenter,
                        "0",
                    )

            # Rótulo do eixo X (sempre preserva Hoje e o dia de pico sem colisão)
            if idx in visible_axis:
                if item.offset_days == 0:
                    axis_text = self._today_label
                elif n <= 7:
                    axis_text = self._weekday_short[item.day.weekday()]
                else:
                    axis_text = self._format_axis_date(item.day)
                painter.setFont(axis_font)
                painter.setPen(c.text if is_accent_bar else c.muted)
                if item.offset_days == 0:
                    f = QFont(axis_font)
                    f.setWeight(QFont.Weight.DemiBold)
                    painter.setFont(f)
                painter.drawText(
                    QRectF(cx - max(slot_w * 0.85, 24.0), baseline_y + 4.0, max(slot_w * 1.7, 48.0), 16.0),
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
