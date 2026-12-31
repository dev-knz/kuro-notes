"""Painel editorial de Estatísticas de Estudo integrado à aba Calendário."""

from __future__ import annotations

import html
from datetime import date, datetime

from PySide6.QtCore import QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPixmap,
    QPolygonF,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import i18n
from .activity_tracker import ActiveStudyTracker
from .flashcards.store import FlashcardStore
from .pomodoro_log import PomodoroLogStore, format_focus_duration
from .stats_widgets import (
    EDITORIAL_SERIF_FAMILIES,
    METRIC_COMBINED,
    METRIC_FOCUS,
    METRIC_REVIEWS,
    DeckMasteryWidget,
    ForecastChartWidget,
    HeroReadinessTitleWidget,
    ReadinessGaugeWidget,
    StudyHeatmapWidget,
    SubjectBarsWidget,
    WeeklyConsistencyWidget,
    create_editorial_serif_font,
    create_editorial_straight_serif_font,
    resolve_editorial_serif_family,
    stats_colors,
)
from .study_stats import HeatmapDay, StudyDashboardData, build_study_dashboard
from .theme import BLUE, LIGHT, PALETTES, Palette, create_ui_font, is_dark_theme

__all__ = [
    "EDITORIAL_SERIF_FAMILIES",
    "StudyStatsPanel",
    "create_editorial_serif_font",
    "create_editorial_straight_serif_font",
    "resolve_editorial_serif_family",
]


def _make_solid_play_icon(color_hex: str) -> QIcon:
    """Desenha um triângulo de play sólido e nítido em HiDPI via QPainter."""
    px = QPixmap(24, 24)
    px.setDevicePixelRatio(2.0)
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    tri = QPolygonF(
        [
            QPointF(3.0, 2.0),
            QPointF(10.5, 6.0),
            QPointF(3.0, 10.0),
        ]
    )
    painter.drawPolygon(tri)
    painter.end()
    return QIcon(px)


def _make_segment_btn(text: str, *, checked: bool = False, parent: QWidget | None = None) -> QPushButton:
    btn = QPushButton(text, parent)
    btn.setObjectName("StudyStatsSegmentBtn")
    btn.setCheckable(True)
    btn.setChecked(checked)
    btn.setFlat(True)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return btn


def _make_segment_group(parent: QWidget | None = None) -> tuple[QFrame, QHBoxLayout]:
    frame = QFrame(parent)
    frame.setObjectName("StudyStatsSegmentGroup")
    frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    lay = QHBoxLayout(frame)
    lay.setContentsMargins(3, 3, 3, 3)
    lay.setSpacing(2)
    return frame, lay


class _StageLegendDot(QWidget):
    """Ponto circular compacto (6px) para a legenda inline de DECK MASTERY."""

    def __init__(self, color: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(7, 7)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(0.5, 0.5, 6.0, 6.0)
        painter.end()


class _KpiRow(QFrame):
    """Linha limpa de KPI (rótulo à esquerda, sub-rótulo + valor em Inter regular à direita)."""

    def __init__(self, *, show_divider: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudyStatsKpiRow" if show_divider else "StudyStatsContent")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)

        self.title_label = QLabel("", self)
        self.title_label.setObjectName("StudyStatsKpiLabel")

        self.sub_label = QLabel("", self)
        self.sub_label.setObjectName("StudyStatsKpiSub")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.value_label = QLabel("—", self)
        self.value_label.setObjectName("StudyStatsKpiValue")
        self.value_label.setFont(create_ui_font(12.5))
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(12)
        lay.addWidget(self.title_label)
        lay.addStretch(1)
        lay.addWidget(self.sub_label)
        lay.addWidget(self.value_label)


class _HeroPartProxy:
    """Adaptador leve para compatibilidade com acessos `hero_value_label` / `hero_word_label`."""

    def __init__(self, widget: HeroReadinessTitleWidget, part: str) -> None:
        self._widget = widget
        self._part = part

    def text(self) -> str:
        return self._widget.value_text() if self._part == "value" else self._widget.word_text()

    def setText(self, text: str) -> None:
        if self._part == "value":
            self._widget.set_value_text(text)
        else:
            self._widget.set_word_text(text)

    def font(self):
        return self._widget.value_font() if self._part == "value" else self._widget.word_font()

    def height(self) -> int:
        return self._widget.height()

    def sizeHint(self) -> QSize:
        return self._widget.sizeHint()

    def geometry(self) -> QRect:
        val_x, val_adv, word_x, word_adv, _base_y, total_h = self._widget.layout_metrics()
        if self._part == "value":
            return QRect(int(round(val_x)), 0, int(round(val_adv)), int(round(total_h)))
        return QRect(int(round(word_x)), 0, int(round(word_adv)), int(round(total_h)))


class _HeroAccuracyProxy:
    """Mantém compatibilidade de atributo `panel.kpi_accuracy.value_label` com testes existentes."""

    def __init__(self, value_label: _HeroPartProxy, sub_label: QLabel, title_label: QLabel) -> None:
        self.value_label = value_label
        self.sub_label = sub_label
        self.title_label = title_label


class StudyStatsPanel(QWidget):
    """Dashboard editorial minimalista de estatísticas de estudo (Pomodoro + Flashcards)."""

    MAX_CONTENT_WIDTH = 1040

    dayClicked = Signal(object)  # datetime.date
    start_due_review_requested = Signal()

    def __init__(
        self,
        *,
        pomodoro_log: PomodoroLogStore | None = None,
        flashcard_store: FlashcardStore | None = None,
        activity_tracker: ActiveStudyTracker | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StudyStatsPanel")
        self.setMinimumWidth(0)

        self._pomodoro_log: PomodoroLogStore | None = pomodoro_log
        self._flashcard_store: FlashcardStore | None = flashcard_store
        self._activity_tracker: ActiveStudyTracker | None = activity_tracker
        self._palette: Palette = PALETTES[LIGHT]
        self._period_days: int | None = 30
        self._heatmap_metric: str = METRIC_COMBINED
        self._forecast_days: int = 14
        self._last_data: StudyDashboardData | None = None
        self._stacked_columns: bool = False

        self._build_ui()
        self.retranslate_ui()
        self.apply_theme(self._palette)

    def _build_ui(self) -> None:
        # ---- Faixa fixa de período (7d | 30d | All), fora da QScrollArea ----
        self.period_bar, period_lay = _make_segment_group(self)

        self.period_7d_btn = _make_segment_btn("7d", checked=False, parent=self.period_bar)
        self.period_30d_btn = _make_segment_btn("30d", checked=True, parent=self.period_bar)
        self.period_all_btn = _make_segment_btn("All", checked=False, parent=self.period_bar)
        self.period_7d_btn.clicked.connect(lambda: self.set_period(7))
        self.period_30d_btn.clicked.connect(lambda: self.set_period(30))
        self.period_all_btn.clicked.connect(lambda: self.set_period(None))

        period_lay.addWidget(self.period_7d_btn)
        period_lay.addWidget(self.period_30d_btn)
        period_lay.addWidget(self.period_all_btn)

        # Wrapper usado apenas quando StudyStatsPanel é exibido standalone (fora do CalendarView)
        self._standalone_header = QWidget(self)
        self._standalone_header.setObjectName("StudyStatsContent")
        standalone_lay = QHBoxLayout(self._standalone_header)
        standalone_lay.setContentsMargins(20, 4, 22, 2)
        standalone_lay.setSpacing(0)
        standalone_lay.addStretch(1)
        standalone_lay.addWidget(self.period_bar)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("StudyStatsScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._scroll_container = QWidget(self._scroll)
        self._scroll_container.setObjectName("StudyStatsContent")
        outer_lay = QHBoxLayout(self._scroll_container)
        outer_lay.setContentsMargins(16, 4, 18, 4)
        outer_lay.setSpacing(0)
        outer_lay.addStretch(1)

        self._content = QWidget(self._scroll_container)
        self._content.setObjectName("StudyStatsContent")
        self._content.setMaximumWidth(self.MAX_CONTENT_WIDTH)
        self._content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer_lay.addWidget(self._content, 100)
        outer_lay.addStretch(1)

        content_lay = QVBoxLayout(self._content)
        content_lay.setContentsMargins(4, 0, 4, 0)
        content_lay.setSpacing(5)

        # ---- 1. Título editorial da página (serifa reta, mesmo ritmo de Calendar/Flashcards) ----
        self.page_title_label = QLabel("", self._content)
        self.page_title_label.setObjectName("StudyStatsPageTitle")
        self.page_title_label.setFont(create_editorial_straight_serif_font(26))
        content_lay.addWidget(self.page_title_label)

        self.due_today_label = QLabel("", self._content)
        self.due_today_label.setObjectName("StudyStatsDueBadge")
        self.due_today_label.hide()

        # ---- 2. Seção Hero assimétrica (Esquerda: Prontidão + Régua + CTA | Direita: 4 linhas KPI) ----
        self._hero_grid = QGridLayout()
        self._hero_grid.setContentsMargins(0, 0, 0, 2)
        self._hero_grid.setHorizontalSpacing(40)
        self._hero_grid.setVerticalSpacing(14)

        self._hero_left = QWidget(self._content)
        self._hero_left.setMinimumWidth(0)
        hl_lay = QVBoxLayout(self._hero_left)
        hl_lay.setContentsMargins(0, 0, 0, 0)
        hl_lay.setSpacing(4)

        self.readiness_kicker = QLabel("", self._hero_left)
        self.readiness_kicker.setObjectName("StudyStatsKicker")
        hl_lay.addWidget(self.readiness_kicker)

        self.hero_title_widget = HeroReadinessTitleWidget(self._hero_left)
        self.hero_value_label = _HeroPartProxy(self.hero_title_widget, "value")
        self.hero_word_label = _HeroPartProxy(self.hero_title_widget, "word")
        hl_lay.addWidget(self.hero_title_widget)

        self.readiness_sub_label = QLabel("", self._hero_left)
        self.readiness_sub_label.setObjectName("StudyStatsHeroSub")
        self.readiness_sub_label.setWordWrap(True)
        hl_lay.addWidget(self.readiness_sub_label)

        self.readiness_gauge = ReadinessGaugeWidget(self._hero_left)
        hl_lay.addWidget(self.readiness_gauge)

        hl_lay.addSpacing(2)
        cta_row = QHBoxLayout()
        cta_row.setContentsMargins(0, 0, 0, 0)
        cta_row.setSpacing(12)

        self.review_cta_btn = QPushButton("", self._hero_left)
        self.review_cta_btn.setObjectName("StudyStatsCtaBtn")
        self.review_cta_btn.setFixedHeight(36)
        self.review_cta_btn.setIconSize(QSize(11, 11))
        self.review_cta_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.review_cta_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.review_cta_btn.clicked.connect(self.start_due_review_requested.emit)

        self.pace_label = QLabel("", self._hero_left)
        self.pace_label.setObjectName("StudyStatsPaceLabel")

        cta_row.addWidget(self.review_cta_btn)
        cta_row.addWidget(self.pace_label)
        cta_row.addStretch(1)
        hl_lay.addLayout(cta_row)

        # Compatibilidade com atributos kpi_accuracy.*
        self.kpi_accuracy = _HeroAccuracyProxy(
            self.hero_value_label,
            self.readiness_sub_label,
            self.readiness_kicker,
        )

        # Coluna direita do Hero: 4 linhas limpas distribuídas verticalmente com equilíbrio
        self._hero_right = QWidget(self._content)
        self._hero_right.setMinimumWidth(0)
        hr_lay = QVBoxLayout(self._hero_right)
        hr_lay.setContentsMargins(0, 0, 0, 0)
        hr_lay.setSpacing(0)
        hr_lay.addStretch(1)

        self.kpi_due = _KpiRow(show_divider=True, parent=self._hero_right)
        self.kpi_streak = _KpiRow(show_divider=True, parent=self._hero_right)
        self.kpi_focus = _KpiRow(show_divider=True, parent=self._hero_right)
        self.kpi_reviews = _KpiRow(show_divider=False, parent=self._hero_right)

        for row in (self.kpi_due, self.kpi_streak, self.kpi_focus, self.kpi_reviews):
            hr_lay.addWidget(row)
        hr_lay.addStretch(1)

        self._hero_grid.addWidget(self._hero_left, 0, 0)
        self._hero_grid.addWidget(self._hero_right, 0, 1)
        self._hero_grid.setColumnStretch(0, 11)
        self._hero_grid.setColumnStretch(1, 10)
        content_lay.addLayout(self._hero_grid)

        content_lay.addWidget(self._make_divider())

        # ---- 3. Seção do Meio: Constância (Semanal + Heatmap) | Próximas Revisões (Resumo + Forecast) ----
        self._middle_grid = QGridLayout()
        self._middle_grid.setContentsMargins(0, 0, 0, 0)
        self._middle_grid.setHorizontalSpacing(40)
        self._middle_grid.setVerticalSpacing(14)

        # Meio esquerda: Constância
        self._mid_left = QWidget(self._content)
        self._mid_left.setMinimumWidth(0)
        ml_lay = QVBoxLayout(self._mid_left)
        ml_lay.setContentsMargins(0, 0, 0, 0)
        ml_lay.setSpacing(4)

        cons_hdr_box = QWidget(self._mid_left)
        cons_hdr_box.setFixedHeight(28)
        cons_hdr = QHBoxLayout(cons_hdr_box)
        cons_hdr.setContentsMargins(0, 0, 0, 0)
        cons_hdr.setSpacing(8)
        self.heatmap_title = QLabel("", cons_hdr_box)
        self.heatmap_title.setObjectName("StudyStatsSectionTitle")
        self.heatmap_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.weekly_progress_label = QLabel("", cons_hdr_box)
        self.weekly_progress_label.setObjectName("StudyStatsDueBadge")
        self.weekly_progress_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        cons_hdr.addWidget(self.heatmap_title, 0, Qt.AlignmentFlag.AlignVCenter)
        cons_hdr.addStretch(1)
        cons_hdr.addWidget(self.weekly_progress_label, 0, Qt.AlignmentFlag.AlignVCenter)
        ml_lay.addWidget(cons_hdr_box)

        self.weekly_widget = WeeklyConsistencyWidget(self._mid_left)
        self.weekly_widget.day_clicked.connect(self.dayClicked.emit)
        ml_lay.addWidget(self.weekly_widget)

        hm_ctrl = QHBoxLayout()
        hm_ctrl.setContentsMargins(0, 4, 0, 0)
        hm_ctrl.setSpacing(8)
        self.heatmap_hint = QLabel("", self._mid_left)
        self.heatmap_hint.setObjectName("StudyStatsHint")
        self.heatmap_hint.hide()
        hm_ctrl.addStretch(1)
        self._hm_segment, hm_seg_lay = _make_segment_group(self._mid_left)
        self.hm_all_btn = _make_segment_btn("All", checked=True, parent=self._hm_segment)
        self.hm_focus_btn = _make_segment_btn("Focus", checked=False, parent=self._hm_segment)
        self.hm_reviews_btn = _make_segment_btn("Reviews", checked=False, parent=self._hm_segment)
        self.hm_all_btn.clicked.connect(lambda: self.set_heatmap_metric(METRIC_COMBINED))
        self.hm_focus_btn.clicked.connect(lambda: self.set_heatmap_metric(METRIC_FOCUS))
        self.hm_reviews_btn.clicked.connect(lambda: self.set_heatmap_metric(METRIC_REVIEWS))
        hm_seg_lay.addWidget(self.hm_all_btn)
        hm_seg_lay.addWidget(self.hm_focus_btn)
        hm_seg_lay.addWidget(self.hm_reviews_btn)
        hm_ctrl.addWidget(self._hm_segment)
        ml_lay.addLayout(hm_ctrl)

        self.heatmap_widget = StudyHeatmapWidget(self._mid_left)
        self.heatmap_widget.day_clicked.connect(self.dayClicked.emit)
        ml_lay.addWidget(self.heatmap_widget)
        ml_lay.addStretch(1)

        # Meio direita: Próximas revisões
        self._mid_right = QWidget(self._content)
        self._mid_right.setMinimumWidth(0)
        mr_lay = QVBoxLayout(self._mid_right)
        mr_lay.setContentsMargins(0, 0, 0, 0)
        mr_lay.setSpacing(4)

        fc_hdr_box = QWidget(self._mid_right)
        fc_hdr_box.setFixedHeight(28)
        fc_hdr = QHBoxLayout(fc_hdr_box)
        fc_hdr.setContentsMargins(0, 0, 0, 0)
        fc_hdr.setSpacing(6)
        self.forecast_title = QLabel("", fc_hdr_box)
        self.forecast_title.setObjectName("StudyStatsSectionTitle")
        self.forecast_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        fc_hdr.addWidget(self.forecast_title, 0, Qt.AlignmentFlag.AlignVCenter)
        fc_hdr.addStretch(1)

        self._fc_segment, fc_seg_lay = _make_segment_group(fc_hdr_box)
        self.forecast_7d_btn = _make_segment_btn("7d", checked=False, parent=self._fc_segment)
        self.forecast_14d_btn = _make_segment_btn("14d", checked=True, parent=self._fc_segment)
        self.forecast_7d_btn.clicked.connect(lambda: self.set_forecast_days(7))
        self.forecast_14d_btn.clicked.connect(lambda: self.set_forecast_days(14))
        fc_seg_lay.addWidget(self.forecast_7d_btn)
        fc_seg_lay.addWidget(self.forecast_14d_btn)
        fc_hdr.addWidget(self._fc_segment, 0, Qt.AlignmentFlag.AlignVCenter)
        mr_lay.addWidget(fc_hdr_box)

        self.forecast_summary_label = QLabel("", self._mid_right)
        self.forecast_summary_label.setObjectName("StudyStatsForecastSummary")
        self.forecast_summary_label.setTextFormat(Qt.TextFormat.RichText)
        self.forecast_summary_label.setWordWrap(True)
        mr_lay.addWidget(self.forecast_summary_label)

        self.forecast_widget = ForecastChartWidget(self._mid_right)
        mr_lay.addWidget(self.forecast_widget)
        mr_lay.addStretch(1)

        self._middle_grid.addWidget(self._mid_left, 0, 0)
        self._middle_grid.addWidget(self._mid_right, 0, 1)
        self._middle_grid.setColumnStretch(0, 11)
        self._middle_grid.setColumnStretch(1, 10)
        content_lay.addLayout(self._middle_grid)

        content_lay.addWidget(self._make_divider())

        # ---- 4. Seção Inferior: Domínio dos Baralhos | Tempo por Matéria ----
        self._lower_grid = QGridLayout()
        self._lower_grid.setContentsMargins(0, 0, 0, 0)
        self._lower_grid.setHorizontalSpacing(40)
        self._lower_grid.setVerticalSpacing(14)

        self._left_col = QWidget(self._content)
        self._left_col.setMinimumWidth(0)
        left_lay = QVBoxLayout(self._left_col)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(6)

        decks_hdr_box = QWidget(self._left_col)
        decks_hdr_box.setFixedHeight(24)
        decks_hdr = QHBoxLayout(decks_hdr_box)
        decks_hdr.setContentsMargins(0, 0, 0, 0)
        decks_hdr.setSpacing(8)
        self.decks_title = QLabel("", decks_hdr_box)
        self.decks_title.setObjectName("StudyStatsSectionTitle")
        self.decks_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        decks_hdr.addWidget(self.decks_title, 0, Qt.AlignmentFlag.AlignVCenter)
        decks_hdr.addStretch(1)

        sc_init = stats_colors(self._palette)
        self._deck_legend_dots: list[_StageLegendDot] = []
        self._deck_legend_labels: list[QLabel] = []
        legend_wrap = QHBoxLayout()
        legend_wrap.setContentsMargins(0, 0, 0, 0)
        legend_wrap.setSpacing(9)
        for col in (sc_init.mastered_fill, sc_init.review_fill, sc_init.learning_fill, sc_init.new_fill):
            item_lay = QHBoxLayout()
            item_lay.setContentsMargins(0, 0, 0, 0)
            item_lay.setSpacing(4)
            dot = _StageLegendDot(col, decks_hdr_box)
            lbl = QLabel("", decks_hdr_box)
            lbl.setObjectName("StudyStatsLegendText")
            item_lay.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
            item_lay.addWidget(lbl, 0, Qt.AlignmentFlag.AlignVCenter)
            self._deck_legend_dots.append(dot)
            self._deck_legend_labels.append(lbl)
            legend_wrap.addLayout(item_lay)
        decks_hdr.addLayout(legend_wrap)

        self.decks_widget = DeckMasteryWidget(self._left_col)
        left_lay.addWidget(decks_hdr_box)
        left_lay.addWidget(self.decks_widget)

        self.reviews_hint_label = QLabel("", self._left_col)
        self.reviews_hint_label.setObjectName("StudyStatsHint")
        self.reviews_hint_label.setWordWrap(True)
        self.reviews_hint_label.hide()
        left_lay.addWidget(self.reviews_hint_label)
        left_lay.addStretch(1)

        self._right_col = QWidget(self._content)
        self._right_col.setMinimumWidth(0)
        right_lay = QVBoxLayout(self._right_col)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(6)

        subjects_hdr_box = QWidget(self._right_col)
        subjects_hdr_box.setFixedHeight(24)
        subjects_hdr = QHBoxLayout(subjects_hdr_box)
        subjects_hdr.setContentsMargins(0, 0, 0, 0)
        subjects_hdr.setSpacing(8)
        self.subjects_title = QLabel("", subjects_hdr_box)
        self.subjects_title.setObjectName("StudyStatsSectionTitle")
        self.subjects_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        subjects_hdr.addWidget(self.subjects_title, 0, Qt.AlignmentFlag.AlignVCenter)
        subjects_hdr.addStretch(1)

        self.subjects_widget = SubjectBarsWidget(self._right_col)
        right_lay.addWidget(subjects_hdr_box)
        right_lay.addWidget(self.subjects_widget)
        right_lay.addStretch(1)

        self._lower_grid.addWidget(self._left_col, 0, 0)
        self._lower_grid.addWidget(self._right_col, 0, 1)
        self._lower_grid.setColumnStretch(0, 11)
        self._lower_grid.setColumnStretch(1, 10)
        content_lay.addLayout(self._lower_grid)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 2, 0, 0)
        footer_row.setSpacing(0)
        footer_row.addStretch(1)
        self.saved_locally_label = QLabel("", self._content)
        self.saved_locally_label.setObjectName("StudyStatsKpiSub")
        self.saved_locally_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        footer_row.addWidget(self.saved_locally_label)
        content_lay.addLayout(footer_row)

        self._scroll.setWidget(self._scroll_container)

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)
        root_lay.addWidget(self._standalone_header, 0)
        root_lay.addWidget(self._scroll, 1)

    def mount_period_bar_in(self, target_layout: QHBoxLayout) -> None:
        """Move a barra fixa de período (7d · 30d · All) para o cabeçalho superior do CalendarView."""
        target_layout.addWidget(self.period_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        self._standalone_header.hide()

    def _make_divider(self, parent: QWidget | None = None) -> QFrame:
        line = QFrame(parent or self._content)
        line.setObjectName("StudyStatsDivider")
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFixedHeight(1)
        return line

    def _relayout_columns(self) -> None:
        narrow = self.width() > 0 and self.width() < 860
        if narrow == self._stacked_columns:
            return
        self._stacked_columns = narrow
        pairs = (
            (self._hero_grid, self._hero_left, self._hero_right),
            (self._middle_grid, self._mid_left, self._mid_right),
            (self._lower_grid, self._left_col, self._right_col),
        )
        for grid, w_left, w_right in pairs:
            grid.removeWidget(w_left)
            grid.removeWidget(w_right)
            if narrow:
                grid.addWidget(w_left, 0, 0)
                grid.addWidget(w_right, 1, 0)
                grid.setColumnStretch(0, 1)
                grid.setColumnStretch(1, 0)
            else:
                grid.addWidget(w_left, 0, 0)
                grid.addWidget(w_right, 0, 1)
                grid.setColumnStretch(0, 11)
                grid.setColumnStretch(1, 10)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._relayout_columns()

    # ------------------------------------------------------------------ #
    # Propriedades e controles                                           #
    # ------------------------------------------------------------------ #

    @property
    def period_days(self) -> int | None:
        return self._period_days

    @property
    def heatmap_metric(self) -> str:
        return self._heatmap_metric

    @property
    def forecast_days(self) -> int:
        return self._forecast_days

    @property
    def last_data(self) -> StudyDashboardData | None:
        return self._last_data

    def set_stores(
        self,
        *,
        pomodoro_log: PomodoroLogStore | None = None,
        flashcard_store: FlashcardStore | None = None,
        activity_tracker: ActiveStudyTracker | None = None,
    ) -> None:
        self._pomodoro_log = pomodoro_log
        self._flashcard_store = flashcard_store
        self._activity_tracker = activity_tracker

    def set_period(self, days: int | None) -> None:
        self._period_days = days
        self.period_7d_btn.setChecked(days == 7)
        self.period_30d_btn.setChecked(days == 30)
        self.period_all_btn.setChecked(days is None)
        self.refresh()

    def set_heatmap_metric(self, metric: str) -> None:
        self._heatmap_metric = metric
        self.hm_all_btn.setChecked(metric == METRIC_COMBINED)
        self.hm_focus_btn.setChecked(metric == METRIC_FOCUS)
        self.hm_reviews_btn.setChecked(metric == METRIC_REVIEWS)
        self.heatmap_widget.set_metric(metric)

    def set_forecast_days(self, days: int) -> None:
        self._forecast_days = 7 if days <= 7 else 14
        self.forecast_7d_btn.setChecked(self._forecast_days == 7)
        self.forecast_14d_btn.setChecked(self._forecast_days == 14)
        self.refresh()

    # ------------------------------------------------------------------ #
    # Tema e i18n                                                        #
    # ------------------------------------------------------------------ #

    def _update_cta_icon(self) -> None:
        is_blue = self._palette.name == BLUE
        is_dark = is_dark_theme(self._palette)
        if self.review_cta_btn.isEnabled():
            cta_icon_col = "#0F1D30" if is_blue else ("#11151C" if is_dark else "#FFFFFF")
        else:
            cta_icon_col = "#A6C4E6" if is_blue else ("#9CA6B5" if is_dark else "#585A56")
        self.review_cta_btn.setIcon(_make_solid_play_icon(cta_icon_col))

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.hero_title_widget.apply_theme(palette)
        self.readiness_gauge.apply_theme(palette)
        self.weekly_widget.apply_theme(palette)
        self.heatmap_widget.apply_theme(palette)
        self.subjects_widget.apply_theme(palette)
        self.decks_widget.apply_theme(palette)
        self.forecast_widget.apply_theme(palette)
        sc = stats_colors(palette)
        for dot, col in zip(
            self._deck_legend_dots,
            (sc.mastered_fill, sc.review_fill, sc.learning_fill, sc.new_fill),
            strict=True,
        ):
            dot.set_color(col)
        self._update_cta_icon()
        if self._last_data is not None:
            self._render_data(self._last_data)

    def _format_heatmap_tooltip(self, day: HeatmapDay) -> str:
        return i18n.tr(
            "stats.heatmap.tooltip",
            date=day.day.strftime("%Y-%m-%d"),
            focus=format_focus_duration(day.focus_minutes),
            reviews=day.review_count,
        )

    def _format_gauge_tooltip(self, accuracy_pct: float | None, target_pct: int) -> str:
        acc = f"{round(accuracy_pct)}%" if accuracy_pct is not None else "—"
        return i18n.tr("stats.readiness.gauge_tooltip", acc=acc, target=target_pct)

    def retranslate_ui(self) -> None:
        self.page_title_label.setText(i18n.tr("stats.page_title"))
        self.period_7d_btn.setText(i18n.tr("stats.period.7d"))
        self.period_30d_btn.setText(i18n.tr("stats.period.30d"))
        self.period_all_btn.setText(i18n.tr("stats.period.all"))

        self.readiness_kicker.setText(i18n.tr("stats.readiness.kicker"))
        self.hero_word_label.setText(i18n.tr("stats.readiness.word"))
        self.readiness_gauge.set_tooltip_formatter(self._format_gauge_tooltip)

        self.kpi_due.title_label.setText(i18n.tr("stats.kpi.due_today_title"))
        self.kpi_streak.title_label.setText(i18n.tr("stats.kpi.streak"))
        self.kpi_focus.title_label.setText(i18n.tr("stats.kpi.active_time"))
        self.kpi_reviews.title_label.setText(i18n.tr("stats.kpi.reviews"))

        self.heatmap_title.setText(i18n.tr("stats.section.consistency"))
        self.heatmap_hint.setText(i18n.tr("stats.heatmap.hint"))
        self.hm_all_btn.setText(i18n.tr("stats.heatmap.all"))
        self.hm_focus_btn.setText(i18n.tr("stats.heatmap.focus"))
        self.hm_reviews_btn.setText(i18n.tr("stats.heatmap.reviews"))

        self.forecast_title.setText(i18n.tr("stats.section.upcoming"))
        self.forecast_7d_btn.setText(i18n.tr("stats.forecast.7d"))
        self.forecast_14d_btn.setText(i18n.tr("stats.forecast.14d"))

        self.decks_title.setText(i18n.tr("stats.section.decks_upper"))
        self.subjects_title.setText(i18n.tr("stats.section.subjects_upper"))
        self.reviews_hint_label.setText(i18n.tr("stats.empty.reviews_hint"))
        self.saved_locally_label.setText(i18n.tr("stats.footer.saved_locally"))

        lower_initials = tuple(i18n.tr(f"stats.weekday.lower.{idx}") for idx in range(7))
        self.weekly_widget.set_weekday_initials(lower_initials)

        initials = tuple(i18n.tr(f"stats.weekday.init.{idx}") for idx in range(7))
        months = tuple(i18n.tr(f"stats.month.{m}") for m in range(1, 13))
        self.heatmap_widget.set_labels(
            weekdays=(initials[0], initials[2], initials[4]),
            months=months,
            less=i18n.tr("stats.heatmap.less"),
            more=i18n.tr("stats.heatmap.more"),
            tooltip_formatter=self._format_heatmap_tooltip,
        )
        self.subjects_widget.set_labels(
            empty_text=i18n.tr("stats.empty.subjects"),
            general_label=i18n.tr("stats.general"),
        )
        stage_labels = (
            i18n.tr("stats.stage.mastered"),
            i18n.tr("stats.stage.review"),
            i18n.tr("stats.stage.learning"),
            i18n.tr("stats.stage.new"),
        )
        for lbl, text in zip(self._deck_legend_labels, stage_labels, strict=True):
            lbl.setText(text)
        self.decks_widget.set_labels(
            stage_labels=stage_labels,
            due_suffix=i18n.tr("stats.due_suffix_short"),
            recall_suffix=i18n.tr("stats.deck.recall_suffix"),
            empty_text=i18n.tr("stats.empty.decks"),
        )
        self.forecast_widget.set_labels(
            today_label=i18n.tr("stats.today"),
            overdue_label=i18n.tr("stats.overdue"),
            empty_text=i18n.tr("stats.empty.forecast"),
            weekday_short=(
                i18n.tr("cal.weekday.mon"),
                i18n.tr("cal.weekday.tue"),
                i18n.tr("cal.weekday.wed"),
                i18n.tr("cal.weekday.thu"),
                i18n.tr("cal.weekday.fri"),
                i18n.tr("cal.weekday.sat"),
                i18n.tr("cal.weekday.sun"),
            ),
            date_formatter=i18n.format_short_date,
        )

        for label in (self.kpi_due.value_label, self.kpi_streak.value_label, self.kpi_focus.value_label, self.kpi_reviews.value_label):
            label.setFont(create_ui_font(12.5))
        self.heatmap_title.setFont(create_ui_font(8.2))
        self.subjects_title.setFont(create_ui_font(8.2))
        self.decks_title.setFont(create_ui_font(8.2))
        self.forecast_title.setFont(create_ui_font(8.2))

        if self._last_data is not None:
            self._render_data(self._last_data)

    # ------------------------------------------------------------------ #
    # Atualização de dados                                               #
    # ------------------------------------------------------------------ #

    def refresh(
        self,
        *,
        today: date | None = None,
        now: datetime | None = None,
    ) -> StudyDashboardData:
        pomo_entries = self._pomodoro_log.list_sessions() if self._pomodoro_log is not None else []
        activity_entries = (
            self._activity_tracker.list_segments() if self._activity_tracker is not None else []
        )
        if self._flashcard_store is not None and self._flashcard_store.workspace is not None:
            decks = self._flashcard_store.list_decks(now=now)
            cards = self._flashcard_store.list_cards()
            reviews = self._flashcard_store.list_review_logs()
        else:
            decks = []
            cards = []
            reviews = []

        data = build_study_dashboard(
            pomo_entries,
            decks,
            cards,
            reviews,
            activity_entries=activity_entries,
            period_days=self._period_days,
            heatmap_days=119,
            forecast_days=self._forecast_days,
            today=today,
        )
        self._last_data = data
        self._render_data(data)
        return data

    def _period_short_label(self) -> str:
        if self._period_days == 7:
            return i18n.tr("stats.period.7d")
        if self._period_days == 30:
            return i18n.tr("stats.period.30d")
        return i18n.tr("stats.period.all")

    def _format_forecast_summary_html(self, data: StudyDashboardData) -> str:
        summary = data.forecast_summary
        if summary is None or (summary.total_upcoming == 0 and summary.today_count == 0):
            return html.escape(i18n.tr("stats.forecast.summary_empty"))

        accent = stats_colors(self._palette).bar_fill.name()

        def _hl(val: str) -> str:
            return f'<span style="color:{accent}; font-weight:600;">{html.escape(val)}</span>'

        if summary.has_peak and summary.peak_date is not None:
            peak_str = i18n.format_short_date(summary.peak_date)
            template = i18n.tr(
                "stats.forecast.summary_with_peak",
                tomorrow="__TOMORROW__",
                rest="__REST__",
                peak_date="__PEAK__",
            )
            escaped = html.escape(template)
            return (
                escaped.replace("__TOMORROW__", _hl(str(summary.tomorrow_count)))
                .replace("__REST__", _hl(str(summary.rest_count)))
                .replace("__PEAK__", _hl(peak_str))
            )

        template = i18n.tr(
            "stats.forecast.summary_no_peak",
            tomorrow="__TOMORROW__",
            rest="__REST__",
        )
        escaped = html.escape(template)
        return escaped.replace("__TOMORROW__", _hl(str(summary.tomorrow_count))).replace(
            "__REST__", _hl(str(summary.rest_count))
        )

    def _render_data(self, data: StudyDashboardData) -> None:
        readiness = data.readiness

        # Hero: Prontidão + Régua + CTA
        if readiness is not None and readiness.accuracy_pct is not None:
            self.hero_value_label.setText(f"{round(readiness.accuracy_pct)}%")
            if readiness.status == "above":
                sub = i18n.tr("stats.readiness.above", target=readiness.target_pct)
            elif readiness.status == "on":
                sub = i18n.tr("stats.readiness.on", target=readiness.target_pct)
            else:
                sub = i18n.tr("stats.readiness.below", target=readiness.target_pct)
            self.readiness_sub_label.setText(sub)
            self.readiness_gauge.set_value(readiness.accuracy_pct, readiness.target_pct)
        else:
            self.hero_value_label.setText("—")
            self.readiness_sub_label.setText(i18n.tr("stats.readiness.empty"))
            self.readiness_gauge.set_value(None, 90)

        due_count = readiness.due_today if readiness is not None else data.due_today_total
        est_min = readiness.estimated_minutes if readiness is not None else 0
        done_today = readiness.done_today if readiness is not None else 0

        if due_count > 0:
            self.review_cta_btn.setText(i18n.tr("stats.cta.review", count=due_count))
            self.review_cta_btn.setEnabled(True)
            self.review_cta_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.pace_label.setText(i18n.tr("stats.cta.pace", min=est_min))
            self.pace_label.show()
        else:
            self.review_cta_btn.setText(i18n.tr("stats.cta.caught_up"))
            self.review_cta_btn.setEnabled(False)
            self.review_cta_btn.setCursor(Qt.CursorShape.ArrowCursor)
            self.pace_label.hide()
        self._update_cta_icon()

        # 4 linhas KPI empilhadas (direita do Hero)
        self.kpi_due.value_label.setText(str(due_count))
        self.kpi_due.sub_label.setText(i18n.tr("stats.kpi.done_today", count=done_today))

        streak = data.heatmap.current_streak
        streak_key = "stats.kpi.streak_days_one" if streak == 1 else "stats.kpi.streak_days_many"
        self.kpi_streak.value_label.setText(i18n.tr(streak_key, count=streak))
        self.kpi_streak.sub_label.setText(
            i18n.tr("stats.kpi.best_short", count=data.heatmap.longest_streak)
        )

        self.kpi_focus.value_label.setText(format_focus_duration(data.period_focus_minutes))
        pomo_count = data.period_focus_sessions
        pomo_key = "stats.kpi.pomodoros_one" if pomo_count == 1 else "stats.kpi.pomodoros_many"
        self.kpi_focus.sub_label.setText(i18n.tr(pomo_key, count=pomo_count))

        self.kpi_reviews.value_label.setText(str(data.period_reviews))
        self.kpi_reviews.sub_label.setText(self._period_short_label())

        # Constância semanal + Heatmap
        if data.weekly is not None:
            self.weekly_widget.set_data(data.weekly)
            self.weekly_progress_label.setText(
                i18n.tr("stats.consistency.week_progress", count=data.weekly.active_days)
            )
        else:
            self.weekly_progress_label.setText("")
        self.heatmap_widget.set_series(data.heatmap)

        # Próximas revisões (resumo + forecast)
        self.forecast_summary_label.setText(self._format_forecast_summary_html(data))
        self.forecast_widget.set_data(data.forecast)

        # Domínio dos baralhos + Tempo por matéria
        self.decks_widget.set_data(data.deck_mastery)
        self.subjects_widget.set_data(data.subjects)
        self.reviews_hint_label.setVisible(
            data.total_all_time_reviews == 0 and bool(data.deck_mastery)
        )
