"""Painel de Estatísticas de Estudo e Heatmap diário integrado à aba Calendário."""

from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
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
    METRIC_COMBINED,
    METRIC_FOCUS,
    METRIC_REVIEWS,
    DeckMasteryWidget,
    ForecastChartWidget,
    StudyHeatmapWidget,
    SubjectBarsWidget,
)
from .study_stats import HeatmapDay, StudyDashboardData, build_study_dashboard
from .theme import LIGHT, PALETTES, Palette, create_mono_font, create_ui_font


def _make_flat_toggle(text: str, *, checked: bool = False, parent: QWidget | None = None) -> QPushButton:
    btn = QPushButton(text, parent)
    btn.setObjectName("StudyStatsFlatBtn")
    btn.setCheckable(True)
    btn.setChecked(checked)
    btn.setFlat(True)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return btn


class _KpiColumn(QWidget):
    """Bloco tipográfico limpo de KPI (sem caixa/borda pesada)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)

        self.title_label = QLabel("", self)
        self.title_label.setObjectName("StudyStatsKpiLabel")

        self.value_label = QLabel("—", self)
        self.value_label.setObjectName("StudyStatsKpiValue")
        self.value_label.setFont(create_mono_font(22.0))

        self.sub_label = QLabel("", self)
        self.sub_label.setObjectName("StudyStatsKpiSub")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 12, 2)
        lay.setSpacing(3)
        lay.addWidget(self.title_label)
        lay.addWidget(self.value_label)
        lay.addWidget(self.sub_label)


class StudyStatsPanel(QWidget):
    """Dashboard minimalista de estatísticas de estudo (Pomodoro + Flashcards)."""

    MAX_CONTENT_WIDTH = 1120

    dayClicked = Signal(object)  # datetime.date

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
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("StudyStatsScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._scroll_container = QWidget(self._scroll)
        self._scroll_container.setObjectName("StudyStatsContent")
        outer_lay = QHBoxLayout(self._scroll_container)
        outer_lay.setContentsMargins(10, 4, 14, 24)
        outer_lay.setSpacing(0)
        outer_lay.addStretch(1)

        self._content = QWidget(self._scroll_container)
        self._content.setObjectName("StudyStatsContent")
        self._content.setMaximumWidth(self.MAX_CONTENT_WIDTH)
        self._content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer_lay.addWidget(self._content, 100)
        outer_lay.addStretch(1)

        content_lay = QVBoxLayout(self._content)
        content_lay.setContentsMargins(4, 4, 4, 8)
        content_lay.setSpacing(20)

        # ---- Faixa superior compacta: seletor de período à direita ----
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)

        self.due_today_label = QLabel("", self._content)
        self.due_today_label.setObjectName("StudyStatsDueBadge")
        self.due_today_label.hide()
        top_row.addStretch(1)

        self.period_7d_btn = _make_flat_toggle("7d", checked=False, parent=self._content)
        self.period_30d_btn = _make_flat_toggle("30d", checked=True, parent=self._content)
        self.period_all_btn = _make_flat_toggle("All", checked=False, parent=self._content)
        self.period_7d_btn.clicked.connect(lambda: self.set_period(7))
        self.period_30d_btn.clicked.connect(lambda: self.set_period(30))
        self.period_all_btn.clicked.connect(lambda: self.set_period(None))

        top_row.addWidget(self.period_7d_btn)
        top_row.addWidget(self.period_30d_btn)
        top_row.addWidget(self.period_all_btn)
        content_lay.addLayout(top_row)

        # ---- Faixa de 5 KPIs tipográficos (incluindo Para hoje integrado) ----
        kpi_row = QHBoxLayout()
        kpi_row.setContentsMargins(0, 0, 0, 4)
        kpi_row.setSpacing(20)

        self.kpi_focus = _KpiColumn(self._content)
        self.kpi_reviews = _KpiColumn(self._content)
        self.kpi_accuracy = _KpiColumn(self._content)
        self.kpi_streak = _KpiColumn(self._content)
        self.kpi_due = _KpiColumn(self._content)

        for col in (
            self.kpi_focus,
            self.kpi_reviews,
            self.kpi_accuracy,
            self.kpi_streak,
            self.kpi_due,
        ):
            kpi_row.addWidget(col, 1)
        content_lay.addLayout(kpi_row)

        content_lay.addWidget(self._make_divider())

        # ---- Seção do Heatmap diário ----
        hm_hdr = QHBoxLayout()
        hm_hdr.setContentsMargins(0, 0, 0, 0)
        hm_hdr.setSpacing(10)

        self.heatmap_title = QLabel("", self._content)
        self.heatmap_title.setObjectName("StudyStatsSectionTitle")
        hm_hdr.addWidget(self.heatmap_title)

        self.heatmap_hint = QLabel("", self._content)
        self.heatmap_hint.setObjectName("StudyStatsHint")
        hm_hdr.addWidget(self.heatmap_hint)
        hm_hdr.addStretch(1)

        self.hm_all_btn = _make_flat_toggle("All", checked=True, parent=self._content)
        self.hm_focus_btn = _make_flat_toggle("Focus", checked=False, parent=self._content)
        self.hm_reviews_btn = _make_flat_toggle("Reviews", checked=False, parent=self._content)
        self.hm_all_btn.clicked.connect(lambda: self.set_heatmap_metric(METRIC_COMBINED))
        self.hm_focus_btn.clicked.connect(lambda: self.set_heatmap_metric(METRIC_FOCUS))
        self.hm_reviews_btn.clicked.connect(lambda: self.set_heatmap_metric(METRIC_REVIEWS))

        hm_hdr.addWidget(self.hm_all_btn)
        hm_hdr.addWidget(self.hm_focus_btn)
        hm_hdr.addWidget(self.hm_reviews_btn)
        content_lay.addLayout(hm_hdr)

        self.heatmap_widget = StudyHeatmapWidget(self._content)
        self.heatmap_widget.day_clicked.connect(self.dayClicked.emit)
        content_lay.addWidget(self.heatmap_widget)

        content_lay.addWidget(self._make_divider())

        # ---- Grade inferior em 2 colunas (empilha em janelas estreitas) ----
        self._lower_grid = QGridLayout()
        self._lower_grid.setContentsMargins(0, 0, 0, 0)
        self._lower_grid.setHorizontalSpacing(28)
        self._lower_grid.setVerticalSpacing(20)

        # Coluna esquerda: Matérias + Domínio por baralho
        self._left_col = QWidget(self._content)
        self._left_col.setMinimumWidth(0)
        left_lay = QVBoxLayout(self._left_col)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(12)

        self.subjects_title = QLabel("", self._left_col)
        self.subjects_title.setObjectName("StudyStatsSectionTitle")
        self.subjects_widget = SubjectBarsWidget(self._left_col)
        left_lay.addWidget(self.subjects_title)
        left_lay.addWidget(self.subjects_widget)

        left_lay.addSpacing(8)
        left_lay.addWidget(self._make_divider(self._left_col))
        left_lay.addSpacing(4)

        self.decks_title = QLabel("", self._left_col)
        self.decks_title.setObjectName("StudyStatsSectionTitle")
        self.decks_widget = DeckMasteryWidget(self._left_col)
        left_lay.addWidget(self.decks_title)
        left_lay.addWidget(self.decks_widget)

        self.reviews_hint_label = QLabel("", self._left_col)
        self.reviews_hint_label.setObjectName("StudyStatsHint")
        self.reviews_hint_label.setWordWrap(True)
        self.reviews_hint_label.hide()
        left_lay.addWidget(self.reviews_hint_label)
        left_lay.addStretch(1)

        # Coluna direita: Previsão de pendências (7d / 14d)
        self._right_col = QWidget(self._content)
        self._right_col.setMinimumWidth(0)
        right_lay = QVBoxLayout(self._right_col)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(12)

        fc_hdr = QHBoxLayout()
        fc_hdr.setContentsMargins(0, 0, 0, 0)
        fc_hdr.setSpacing(8)
        self.forecast_title = QLabel("", self._right_col)
        self.forecast_title.setObjectName("StudyStatsSectionTitle")
        fc_hdr.addWidget(self.forecast_title)
        fc_hdr.addStretch(1)

        self.forecast_7d_btn = _make_flat_toggle("7d", checked=False, parent=self._right_col)
        self.forecast_14d_btn = _make_flat_toggle("14d", checked=True, parent=self._right_col)
        self.forecast_7d_btn.clicked.connect(lambda: self.set_forecast_days(7))
        self.forecast_14d_btn.clicked.connect(lambda: self.set_forecast_days(14))
        fc_hdr.addWidget(self.forecast_7d_btn)
        fc_hdr.addWidget(self.forecast_14d_btn)
        right_lay.addLayout(fc_hdr)

        self.forecast_widget = ForecastChartWidget(self._right_col)
        right_lay.addWidget(self.forecast_widget)
        right_lay.addStretch(1)

        self._lower_grid.addWidget(self._left_col, 0, 0)
        self._lower_grid.addWidget(self._right_col, 0, 1)
        self._lower_grid.setColumnStretch(0, 11)
        self._lower_grid.setColumnStretch(1, 10)
        content_lay.addLayout(self._lower_grid)
        content_lay.addStretch(1)

        self._scroll.setWidget(self._scroll_container)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._scroll, 1)

    def _make_divider(self, parent: QWidget | None = None) -> QFrame:
        line = QFrame(parent or self._content)
        line.setObjectName("StudyStatsDivider")
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFixedHeight(1)
        return line

    # ------------------------------------------------------------------ #
    # API pública                                                        #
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
        if activity_tracker is not None or self._activity_tracker is None:
            self._activity_tracker = activity_tracker
        self.refresh()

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

    def refresh(self, *, now: datetime | None = None, today: date | None = None) -> StudyDashboardData:
        """Recarrega dados locais do Pomodoro, atividade ativa e Flashcards e atualiza os widgets."""
        pomo_entries = self._pomodoro_log.list_sessions() if self._pomodoro_log is not None else []
        activity_entries = (
            self._activity_tracker.list_segments() if self._activity_tracker is not None else []
        )
        if self._flashcard_store is not None:
            decks = self._flashcard_store.list_decks(now=now)
            cards = self._flashcard_store.list_cards()
            reviews = self._flashcard_store.list_review_logs()
        else:
            decks, cards, reviews = [], [], []

        tz = now.tzinfo if (now is not None and now.tzinfo is not None) else None
        ref_today = today if today is not None else (now.date() if now is not None else None)

        data = build_study_dashboard(
            pomo_entries,
            decks,
            cards,
            reviews,
            activity_entries=activity_entries,
            period_days=self._period_days,
            heatmap_days=252,
            forecast_days=self._forecast_days,
            today=ref_today,
            tz=tz,
        )
        self._last_data = data
        self._apply_data(data)
        return data

    def _apply_data(self, data: StudyDashboardData) -> None:
        # Mantém texto acessível em due_today_label + popula o 5º KPI (Para hoje)
        if data.overdue_total > 0:
            self.due_today_label.setText(
                i18n.tr(
                    "stats.kpi.due_today_overdue",
                    total=data.due_today_total,
                    overdue=data.overdue_total,
                )
            )
            self.kpi_due.sub_label.setText(
                f"{data.overdue_total} {i18n.tr('stats.overdue').lower()}"
            )
        else:
            self.due_today_label.setText(
                i18n.tr("stats.kpi.due_today", count=data.due_today_total)
            )
            self.kpi_due.sub_label.setText(
                i18n.tr("stats.kpi.all_caught_up") if data.due_today_total == 0 else i18n.tr("stats.today")
            )
        self.kpi_due.value_label.setText(str(data.due_today_total))

        # KPI 1: Tempo total estudado (ativo + Pomodoro deduplicado)
        self.kpi_focus.value_label.setText(format_focus_duration(data.period_focus_minutes))
        active_mins = (
            max(1, int(round(data.period_active_seconds / 60.0)))
            if data.period_active_seconds >= 30
            else 0
        )
        if active_mins > 0:
            sub_key = (
                "stats.kpi.study_sub_active_and_pomo_one"
                if data.period_focus_sessions == 1
                else "stats.kpi.study_sub_active_and_pomo"
            )
            self.kpi_focus.sub_label.setText(
                i18n.tr(
                    sub_key,
                    active=format_focus_duration(active_mins),
                    count=data.period_focus_sessions,
                )
            )
        else:
            sess_key = (
                "stats.kpi.sessions_one"
                if data.period_focus_sessions == 1
                else "stats.kpi.sessions_many"
            )
            self.kpi_focus.sub_label.setText(i18n.tr(sess_key, count=data.period_focus_sessions))

        # KPI 2: Cards revisados
        self.kpi_reviews.value_label.setText(str(data.period_reviews))
        self.kpi_reviews.sub_label.setText(self._period_label_text())

        # KPI 3: Taxa de acerto
        if data.period_accuracy is None:
            self.kpi_accuracy.value_label.setText("—")
        else:
            self.kpi_accuracy.value_label.setText(f"{round(data.period_accuracy)}%")
        self.kpi_accuracy.sub_label.setText(self._period_label_text())

        # KPI 4: Sequência (Streak)
        streak_key = (
            "stats.kpi.streak_days_one"
            if data.heatmap.current_streak == 1
            else "stats.kpi.streak_days_many"
        )
        self.kpi_streak.value_label.setText(i18n.tr(streak_key, count=data.heatmap.current_streak))
        self.kpi_streak.sub_label.setText(
            i18n.tr("stats.kpi.best_streak", count=data.heatmap.longest_streak)
        )

        # Gráficos
        self.heatmap_widget.set_series(data.heatmap)
        self.subjects_widget.set_data(data.subjects)
        self.decks_widget.set_data(data.deck_mastery)
        self.forecast_widget.set_data(data.forecast)

        # Nota discreta apenas se existem decks mas ainda nenhuma revisão no log
        show_hint = bool(data.deck_mastery) and data.total_all_time_reviews == 0
        self.reviews_hint_label.setVisible(show_hint)

    def _period_label_text(self) -> str:
        if self._period_days == 7:
            return i18n.tr("stats.period.7d")
        if self._period_days == 30:
            return i18n.tr("stats.period.30d")
        return i18n.tr("stats.period.all")

    def _format_heatmap_tooltip(self, item: HeatmapDay) -> str:
        date_str = item.day.strftime("%d/%m/%Y") if i18n.get_language() == i18n.LANG_PT_BR else item.day.strftime("%Y-%m-%d")
        return i18n.tr(
            "stats.heatmap.tooltip",
            date=date_str,
            focus=format_focus_duration(item.focus_minutes),
            reviews=item.review_count,
        )

    def apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.heatmap_widget.apply_theme(palette)
        self.subjects_widget.apply_theme(palette)
        self.decks_widget.apply_theme(palette)
        self.forecast_widget.apply_theme(palette)
        self.update()

    def retranslate_ui(self) -> None:
        self.period_7d_btn.setText(i18n.tr("stats.period.7d"))
        self.period_30d_btn.setText(i18n.tr("stats.period.30d"))
        self.period_all_btn.setText(i18n.tr("stats.period.all"))

        self.kpi_focus.title_label.setText(i18n.tr("stats.kpi.focus"))
        self.kpi_reviews.title_label.setText(i18n.tr("stats.kpi.reviews"))
        self.kpi_accuracy.title_label.setText(i18n.tr("stats.kpi.accuracy"))
        self.kpi_streak.title_label.setText(i18n.tr("stats.kpi.streak"))
        self.kpi_due.title_label.setText(i18n.tr("stats.kpi.due_today_title"))

        self.heatmap_title.setText(i18n.tr("stats.section.heatmap"))
        self.heatmap_hint.setText(i18n.tr("stats.heatmap.hint"))
        self.hm_all_btn.setText(i18n.tr("stats.heatmap.all"))
        self.hm_focus_btn.setText(i18n.tr("stats.heatmap.focus"))
        self.hm_reviews_btn.setText(i18n.tr("stats.heatmap.reviews"))

        self.subjects_title.setText(i18n.tr("stats.section.subjects"))
        self.decks_title.setText(i18n.tr("stats.section.decks"))
        self.forecast_title.setText(i18n.tr("stats.section.forecast"))
        self.forecast_7d_btn.setText(i18n.tr("stats.forecast.7d"))
        self.forecast_14d_btn.setText(i18n.tr("stats.forecast.14d"))
        self.reviews_hint_label.setText(i18n.tr("stats.empty.reviews_hint"))

        # Rótulos localizados dos widgets QPainter
        months = tuple(i18n.tr(f"stats.month.{m}") for m in range(1, 13))
        # calendar.weekday.0 = Sun .. 6 = Sat -> Mon=1, Wed=3, Fri=5
        hm_weekdays = (
            i18n.tr("calendar.weekday.1"),
            i18n.tr("calendar.weekday.3"),
            i18n.tr("calendar.weekday.5"),
        )
        # Forecast usa Python weekday() onde 0=Mon..6=Sun
        fc_weekdays = (
            i18n.tr("calendar.weekday.1"),
            i18n.tr("calendar.weekday.2"),
            i18n.tr("calendar.weekday.3"),
            i18n.tr("calendar.weekday.4"),
            i18n.tr("calendar.weekday.5"),
            i18n.tr("calendar.weekday.6"),
            i18n.tr("calendar.weekday.0"),
        )

        self.heatmap_widget.set_labels(
            weekdays=hm_weekdays,
            months=months,
            less=i18n.tr("stats.heatmap.less"),
            more=i18n.tr("stats.heatmap.more"),
            tooltip_formatter=self._format_heatmap_tooltip,
        )
        self.subjects_widget.set_labels(
            general_label=i18n.tr("stats.general"),
            empty_text=i18n.tr("stats.empty.subjects"),
        )
        self.decks_widget.set_labels(
            empty_text=i18n.tr("stats.empty.decks"),
            due_suffix=i18n.tr("stats.due_suffix"),
            stage_labels=(
                i18n.tr("stats.stage.mastered"),
                i18n.tr("stats.stage.review"),
                i18n.tr("stats.stage.learning"),
                i18n.tr("stats.stage.new"),
            ),
        )
        self.forecast_widget.set_labels(
            today_label=i18n.tr("stats.today"),
            overdue_label=i18n.tr("stats.overdue"),
            empty_text=i18n.tr("stats.empty.forecast"),
            weekday_short=fc_weekdays,
        )

        # Atualiza textos dependentes de idioma se já houver dados carregados
        if self._last_data is not None:
            self._apply_data(self._last_data)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        should_stack = self.width() < 760
        if should_stack != self._stacked_columns:
            self._stacked_columns = should_stack
            self._lower_grid.removeWidget(self._left_col)
            self._lower_grid.removeWidget(self._right_col)
            if should_stack:
                self._lower_grid.addWidget(self._left_col, 0, 0)
                self._lower_grid.addWidget(self._right_col, 1, 0)
                self._lower_grid.setColumnStretch(0, 1)
                self._lower_grid.setColumnStretch(1, 0)
            else:
                self._lower_grid.addWidget(self._left_col, 0, 0)
                self._lower_grid.addWidget(self._right_col, 0, 1)
                self._lower_grid.setColumnStretch(0, 11)
                self._lower_grid.setColumnStretch(1, 10)


__all__ = ["StudyStatsPanel", "create_ui_font"]
