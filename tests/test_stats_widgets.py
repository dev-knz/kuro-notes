"""Testes de renderização, interação e temas dos widgets de estatísticas (`mdnotes.stats_widgets`)."""

from __future__ import annotations

import os
import unittest
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from mdnotes.stats_widgets import (
    METRIC_COMBINED,
    METRIC_FOCUS,
    METRIC_REVIEWS,
    DeckMasteryWidget,
    ForecastChartWidget,
    StudyHeatmapWidget,
    SubjectBarsWidget,
    stats_colors,
)
from mdnotes.study_stats import (
    DeckMasteryStat,
    ForecastDay,
    HeatmapDay,
    HeatmapSeries,
    SubjectStat,
)
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES


def _mouse_event(
    etype: QEvent.Type,
    pos: QPointF,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
) -> QMouseEvent:
    buttons = button if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove) else Qt.MouseButton.NoButton
    return QMouseEvent(etype, pos, pos, button, buttons, Qt.KeyboardModifier.NoModifier)


class StatsWidgetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _sample_series(self) -> HeatmapSeries:
        end = date(2026, 12, 28)
        days = tuple(
            HeatmapDay(
                day=end - timedelta(days=132 - i),
                focus_minutes=25 if i % 3 == 0 else 0,
                review_count=12 if i % 4 == 0 else 0,
                level_combined=(i % 5),
                level_focus=(i % 5),
                level_reviews=((i + 2) % 5),
            )
            for i in range(133)
        )
        return HeatmapSeries(
            days=days,
            current_streak=3,
            longest_streak=7,
            active_days=45,
            total_focus_minutes=1100,
            total_reviews=380,
        )

    def test_theme_palettes_distinct_for_light_dark_and_blue(self) -> None:
        c_light = stats_colors(PALETTES[LIGHT])
        c_dark = stats_colors(PALETTES[DARK])
        c_blue = stats_colors(PALETTES[BLUE])

        self.assertEqual(len(c_light.heatmap_levels), 5)
        self.assertEqual(len(c_dark.heatmap_levels), 5)
        self.assertEqual(len(c_blue.heatmap_levels), 5)
        # Azul-ardósia deve ter paleta própria (não cair no ramo dark genérico)
        self.assertNotEqual(c_blue.heatmap_levels[0].name(), c_dark.heatmap_levels[0].name())
        self.assertNotEqual(c_blue.heatmap_levels[4].name(), c_dark.heatmap_levels[4].name())
        self.assertNotEqual(c_light.heatmap_levels[0].name(), c_dark.heatmap_levels[0].name())

    def test_heatmap_renders_emits_day_clicked_and_formats_tooltip(self) -> None:
        hm = StudyHeatmapWidget()
        series = self._sample_series()
        hm.set_series(series)
        hm.resize(820, 150)
        hm.show()
        try:
            self.assertEqual(hm.minimumWidth(), 0)
            for theme_key in (LIGHT, DARK, BLUE):
                hm.apply_theme(PALETTES[theme_key])
                for metric in (METRIC_COMBINED, METRIC_FOCUS, METRIC_REVIEWS):
                    hm.set_metric(metric)
                    self.assertFalse(hm.grab().isNull())

            target_day = date(2026, 12, 28)
            rect = hm.cell_rect_for_date(target_day)
            self.assertIsNotNone(rect)
            assert rect is not None
            # Célula inteira dentro dos limites do widget (sem clipping)
            self.assertGreaterEqual(rect.left(), 0.0)
            self.assertLessEqual(rect.right(), float(hm.width()))
            self.assertLessEqual(rect.bottom(), float(hm.height()))

            clicked: list[date] = []
            hm.day_clicked.connect(clicked.append)
            center = rect.center()
            hm.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, center, Qt.MouseButton.NoButton))
            hm.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, center, Qt.MouseButton.LeftButton))
            self.assertEqual(clicked, [target_day])

            tip = hm.tooltip_for_day(series.days[-1])
            self.assertIn("2026-12-28", tip)
            self.assertIn("cards", tip)
        finally:
            hm.close()
            hm.deleteLater()

    def test_subject_bars_deck_mastery_and_forecast_render_empty_and_populated(self) -> None:
        subj = SubjectBarsWidget()
        mastery = DeckMasteryWidget()
        forecast = ForecastChartWidget()
        try:
            for w in (subj, mastery, forecast):
                w.resize(460, 200)
                w.show()
                self.assertEqual(w.minimumWidth(), 0)
                # Estado vazio
                self.assertFalse(w.grab().isNull())

            subj.set_data(
                [
                    SubjectStat("Matemática", False, 7200, 120, 4, 66.7),
                    SubjectStat("Geral", True, 3600, 60, 2, 33.3),
                ]
            )
            mastery.set_data(
                [
                    DeckMasteryStat(1, "Cálculo", 20, 4, 3, 5, 8, 6, 2, 15, 13, 86.7),
                    DeckMasteryStat(2, "História", 10, 10, 0, 0, 0, 10, 0, 0, 0, None),
                ]
            )
            today = date(2026, 12, 28)
            f_days = [
                ForecastDay(today, 0, 5, 3, (("Cálculo", 5), ("História", 3))),
                *[
                    ForecastDay(today + timedelta(days=i), i, i % 4, 0, (("Cálculo", i % 4),))
                    for i in range(1, 14)
                ],
            ]
            forecast.set_data(f_days)

            for theme_key in (LIGHT, DARK, BLUE):
                p = PALETTES[theme_key]
                for w in (subj, mastery, forecast):
                    w.apply_theme(p)
                    w.resize(460, max(w.sizeHint().height(), 180))
                    self.assertFalse(w.grab().isNull())

            tip0 = forecast.tooltip_for_day(f_days[0])
            self.assertIn("Today", tip0)
            self.assertIn("Overdue", tip0)
            self.assertIn("Cálculo", tip0)
        finally:
            for w in (subj, mastery, forecast):
                w.close()
                w.deleteLater()

    def test_heatmap_month_labels_en_pt_br_and_legend_no_clipping(self) -> None:
        from mdnotes import i18n
        from mdnotes.study_stats_panel import StudyStatsPanel

        prev_lang = i18n.get_language()
        panel = StudyStatsPanel()
        try:
            for lang, expected_months in (
                (i18n.LANG_EN, {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"}),
                (i18n.LANG_PT_BR, {"Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"}),
            ):
                i18n.set_language(lang)
                panel.retranslate_ui()
                panel.refresh(today=date(2026, 12, 28))
                for rw, rh in ((1280, 720), (1440, 900)):
                    panel.resize(rw, rh)
                    panel.show()
                    QApplication.processEvents()
                    hm = panel.heatmap_widget
                    labels = hm.month_labels_rendered()
                    self.assertGreaterEqual(len(labels), 4)
                    for lbl in labels:
                        self.assertNotIn("cal", lbl.casefold())
                        self.assertIn(lbl, expected_months)
                    rects, _marks, *_ = hm._compute_layout()
                    self.assertTrue(rects)
                    self.assertGreaterEqual(rects[0][0].width(), 13.0)
                    leg = hm.legend_rect()
                    self.assertFalse(leg.isNull())
                    self.assertLessEqual(leg.bottom(), float(hm.height()) - 4.0)
                    self.assertGreaterEqual(hm.minimumSizeHint().height(), int(leg.bottom()) + 4)
        finally:
            i18n.set_language(prev_lang)
            panel.close()
            panel.deleteLater()

    def test_heatmap_cell_color_matches_tooltip_and_invalidates_stale_cache(self) -> None:
        from datetime import datetime, timezone

        from mdnotes.pomodoro_log import PomodoroSession
        from mdnotes.study_stats import build_heatmap_series

        end = date(2026, 12, 28)
        hm = StudyHeatmapWidget()
        hm.resize(860, 182)
        hm.show()
        try:
            # 1) Primeiro carrega série vazia e renderiza (popula _cell_rects)
            empty_series = build_heatmap_series(end, 140, [], [])
            hm.set_series(empty_series)
            self.assertFalse(hm.grab().isNull())

            # 2) Atualiza com dados reais em 2026-12-27 (revisões) e 2026-12-28 (foco) SEM pintar ainda
            pomo = [
                PomodoroSession(
                    timestamp="2026-12-28T10:30:00+00:00",
                    date="2026-12-28",
                    duration_minutes=25,
                    target="lei8112",
                )
            ]
            revs = [
                {
                    "deck_id": 1,
                    "rating": "good",
                    "reviewed_at": datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc),
                }
            ]
            populated = build_heatmap_series(end, 140, pomo, revs, tz=timezone.utc)
            hm.set_series(populated)
            hm.resize(960, 182)

            # Hit-test imediato após set_series/resize deve refletir os NOVOS dados
            rect_28 = hm.cell_rect_for_date(date(2026, 12, 28))
            self.assertIsNotNone(rect_28)
            assert rect_28 is not None
            day_28 = hm.day_at(rect_28.center())
            self.assertIsNotNone(day_28)
            assert day_28 is not None
            self.assertEqual(day_28.day, date(2026, 12, 28))
            self.assertEqual(day_28.focus_minutes, 25)
            self.assertGreater(hm.level_for_date(date(2026, 12, 28)), 0)

            # Invariante global: para todas as células em todos os 3 modos, cor > 0 <-> dado > 0
            for metric in (METRIC_COMBINED, METRIC_FOCUS, METRIC_REVIEWS):
                hm.set_metric(metric)
                for item in populated.days:
                    lvl = hm.level_for_date(item.day)
                    tip = hm.tooltip_for_day(item)
                    if metric == METRIC_COMBINED:
                        has_activity = item.focus_minutes > 0 or item.review_count > 0
                    elif metric == METRIC_FOCUS:
                        has_activity = item.focus_minutes > 0
                    else:
                        has_activity = item.review_count > 0
                    self.assertEqual(lvl > 0, has_activity, msg=f"{metric} {item.day}: lvl={lvl}, tip={tip}")
                    if lvl > 0:
                        self.assertFalse("0m" in tip and "0 cards" in tip)
        finally:
            hm.close()
            hm.deleteLater()

    def test_stats_panel_centered_max_width_baseline_and_themes_at_desktop_sizes(self) -> None:
        from mdnotes.study_stats_panel import StudyStatsPanel

        panel = StudyStatsPanel()
        try:
            today = date(2026, 12, 28)
            panel.refresh(today=today)
            panel.forecast_widget.set_data(
                [
                    ForecastDay(today, 0, 4, 2, (("Cálculo", 6),)),
                    ForecastDay(today + timedelta(days=1), 1, 0, 0, ()),
                    ForecastDay(today + timedelta(days=2), 2, 3, 0, (("Cálculo", 3),)),
                ]
            )
            for theme_key in (LIGHT, DARK, BLUE):
                p = PALETTES[theme_key]
                panel.apply_theme(p)
                for rw, rh in ((1440, 900), (1280, 720)):
                    panel.resize(rw, rh)
                    panel.show()
                    for _ in range(3):
                        QApplication.processEvents()
                    self.assertLessEqual(panel._content.width(), StudyStatsPanel.MAX_CONTENT_WIDTH)
                    self.assertGreater(panel._content.width(), 700)
                    self.assertTrue(panel.kpi_due.isVisible())
                    hm = panel.heatmap_widget
                    leg = hm.legend_rect()
                    self.assertFalse(leg.isNull())
                    self.assertLessEqual(leg.bottom(), float(hm.height()) - 4.0)
                    base_y = panel.forecast_widget.baseline_y()
                    self.assertGreater(base_y, 40.0)
                    self.assertLess(base_y, float(panel.forecast_widget.height()))
                    self.assertFalse(panel.grab().isNull())
        finally:
            panel.close()
            panel.deleteLater()

    def test_readiness_gauge_weekly_pills_and_forecast_axis_break(self) -> None:
        from mdnotes.stats_widgets import ReadinessGaugeWidget, WeeklyConsistencyWidget
        from mdnotes.study_stats import WeeklyConsistency, WeeklyDay

        gauge = ReadinessGaugeWidget()
        weekly_w = WeeklyConsistencyWidget()
        forecast = ForecastChartWidget()
        try:
            gauge.resize(400, 48)
            gauge.show()
            gauge.set_value(None, target_pct=90)
            self.assertIsNone(gauge.pin_x())
            self.assertFalse(gauge.grab().isNull())

            gauge.set_value(65.0, target_pct=90)
            x65 = gauge.pin_x()
            gauge.set_value(90.0, target_pct=90)
            x90 = gauge.pin_x()
            gauge.set_value(95.0, target_pct=90)
            x95 = gauge.pin_x()
            assert x65 is not None and x90 is not None and x95 is not None
            self.assertLess(x65, x90)
            self.assertLess(x90, x95)

            for theme_key in (LIGHT, DARK, BLUE):
                gauge.apply_theme(PALETTES[theme_key])
                self.assertFalse(gauge.grab().isNull())

            # 7 pílulas semanais com clique emitindo a data exata
            monday = date(2026, 12, 28)
            wk = WeeklyConsistency(
                days=tuple(
                    WeeklyDay(
                        date=monday + timedelta(days=i),
                        weekday_index=i,
                        active=(i < 3),
                        is_today=(i == 2),
                        focus_seconds=600 if i < 3 else 0,
                        cards_reviewed=5 if i == 2 else 0,
                    )
                    for i in range(7)
                ),
                active_days=3,
            )
            weekly_w.set_data(wk)
            weekly_w.resize(420, 52)
            weekly_w.show()
            clicked: list[date] = []
            weekly_w.day_clicked.connect(clicked.append)
            for theme_key in (LIGHT, DARK, BLUE):
                weekly_w.apply_theme(PALETTES[theme_key])
                self.assertFalse(weekly_w.grab().isNull())
            rect_2 = weekly_w.pill_rect_for_index(2)
            self.assertIsNotNone(rect_2)
            assert rect_2 is not None
            weekly_w.mousePressEvent(
                _mouse_event(QEvent.Type.MouseButtonPress, rect_2.center(), Qt.MouseButton.LeftButton)
            )
            self.assertEqual(clicked, [date(2026, 12, 30)])

            # Eixo quebrado no ForecastChartWidget quando há outlier (25 vs 2)
            today = date(2026, 12, 30)
            outlier_days = [
                ForecastDay(today + timedelta(days=i), i, c, 0, ())
                for i, c in enumerate([2, 1, 25, 1, 0, 1, 2])
            ]
            forecast.set_data(outlier_days)
            forecast.resize(460, 186)
            forecast.show()
            self.assertTrue(forecast.has_axis_break())
            self.assertFalse(forecast.grab().isNull())

            balanced_days = [
                ForecastDay(today + timedelta(days=i), i, c, 0, ())
                for i, c in enumerate([2, 3, 6, 2, 1, 0, 4])
            ]
            forecast.set_data(balanced_days)
            self.assertFalse(forecast.has_axis_break())
            self.assertFalse(forecast.grab().isNull())
        finally:
            for w in (gauge, weekly_w, forecast):
                w.close()
                w.deleteLater()

    def test_readiness_gauge_contrast_ratios_across_all_three_themes(self) -> None:
        from PySide6.QtGui import QColor

        def _rel_luminance(col: QColor) -> float:
            def _chan(v: float) -> float:
                c = v / 255.0
                return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

            return 0.2126 * _chan(col.red()) + 0.7152 * _chan(col.green()) + 0.0722 * _chan(col.blue())

        def _contrast(c1: QColor, c2: QColor) -> float:
            l1, l2 = _rel_luminance(c1), _rel_luminance(c2)
            hi, lo = max(l1, l2), min(l1, l2)
            return (hi + 0.05) / (lo + 0.05)

        for theme_key in (LIGHT, DARK, BLUE):
            pal = PALETTES[theme_key]
            bg = QColor(pal.editor_bg)
            sc = stats_colors(pal)
            # Sem alpha ultra-baixo nos ticks e rótulos da régua
            self.assertEqual(sc.gauge_tick_minor.alpha(), 255, theme_key)
            self.assertEqual(sc.gauge_tick_major.alpha(), 255, theme_key)
            self.assertEqual(sc.gauge_label.alpha(), 255, theme_key)
            # Contraste mínimo real contra o fundo do tema
            self.assertGreaterEqual(_contrast(sc.gauge_tick_minor, bg), 2.5, theme_key)
            self.assertGreaterEqual(_contrast(sc.gauge_tick_major, bg), 4.5, theme_key)
            self.assertGreaterEqual(_contrast(sc.gauge_label, bg), 4.5, theme_key)

    def test_subject_bars_percentages_sum_to_100_and_forecast_axis_respects_locale(self) -> None:
        from mdnotes import i18n
        from mdnotes.activity_tracker import ActivitySegment
        from mdnotes.study_stats import build_study_dashboard, build_subject_breakdown
        from mdnotes.study_stats_panel import StudyStatsPanel

        # 1) Soma exata 100% em Time by Subject (evitando 79% + 20% = 99% e 33+33+33=99)
        segs_two = [
            ActivitySegment("2026-12-30", "2026-12-30T10:00:00-04:00", "2026-12-30T10:23:00-04:00", 1380, "Flashcards"),
            ActivitySegment("2026-12-30", "2026-12-30T11:00:00-04:00", "2026-12-30T11:06:00-04:00", 360, "General"),
            ActivitySegment("2026-12-30", "2026-12-30T12:00:00-04:00", "2026-12-30T12:00:15-04:00", 15, "Tiny"),
        ]
        breakdown = build_subject_breakdown([], activity_entries=segs_two, end_date=date(2026, 12, 30))
        self.assertEqual(len(breakdown), 2)
        self.assertAlmostEqual(sum(item.percent for item in breakdown), 100.0, places=1)

        bars = SubjectBarsWidget()
        bars.set_data(breakdown)
        self.assertEqual(sum(bars.displayed_percents()), 100)

        bars.set_data(
            [
                SubjectStat("A", False, 600, 10, 0, 33.3),
                SubjectStat("B", False, 600, 10, 0, 33.3),
                SubjectStat("C", False, 600, 10, 0, 33.3),
            ]
        )
        self.assertEqual(sum(bars.displayed_percents()), 100)
        bars.close()
        bars.deleteLater()

        # 2) Forecast X-axis respeita locale (en: Dec/Jan, pt_BR: DD/MM)
        prev_lang = i18n.get_language()
        panel = StudyStatsPanel()
        try:
            today = date(2026, 12, 30)
            days_14 = [
                ForecastDay(today + timedelta(days=i), i, 2 if i in (0, 2, 13) else 0, 0, ())
                for i in range(14)
            ]
            panel.forecast_widget.set_data(days_14)
            panel.forecast_widget.resize(480, 186)

            i18n.set_language(i18n.LANG_EN)
            panel.retranslate_ui()
            en_labels = panel.forecast_widget.axis_labels_rendered()
            self.assertEqual(en_labels[0], "Today")
            self.assertTrue(any("Jan" in lbl or "Dec" in lbl for lbl in en_labels[1:]), en_labels)
            self.assertFalse(any("/" in lbl for lbl in en_labels[1:]), en_labels)

            i18n.set_language(i18n.LANG_PT_BR)
            panel.retranslate_ui()
            pt_labels = panel.forecast_widget.axis_labels_rendered()
            self.assertEqual(pt_labels[0], "Hoje")
            self.assertTrue(any("/" in lbl for lbl in pt_labels[1:]), pt_labels)

            # 3) Consistência estrita entre pílula W (quarta) e célula de quarta no heatmap All
            dash = build_study_dashboard(
                [],
                [],
                [],
                [],
                activity_entries=segs_two,
                today=date(2026, 12, 30),
            )
            assert dash.weekly is not None
            wed_pill = dash.weekly.days[2]  # 2026-12-30 (Wed)
            wed_hm = dash.heatmap.days[-1]
            self.assertEqual(wed_pill.date, date(2026, 12, 30))
            self.assertEqual(wed_hm.day, date(2026, 12, 30))
            self.assertTrue(wed_pill.active)
            self.assertGreater(wed_hm.level_combined, 0)
            self.assertEqual(dash.weekly.active_days, 1)

            # E o botão CTA em pílula tem ícone sólido não-nulo e altura fixa 36px
            self.assertEqual(panel.review_cta_btn.height(), 36)
            self.assertFalse(panel.review_cta_btn.icon().isNull())
        finally:
            i18n.set_language(prev_lang)
            panel.close()
            panel.deleteLater()

    def test_period_bar_outside_scroll_area_and_fits_1440x900(self) -> None:
        from mdnotes.calendar_view import CalendarView
        from mdnotes.study_stats_panel import StudyStatsPanel

        # 1) Standalone StudyStatsPanel: period_bar fica fora da QScrollArea
        panel = StudyStatsPanel()
        try:
            panel.resize(1280, 620)
            panel.show()
            QApplication.processEvents()
            self.assertFalse(panel._scroll.isAncestorOf(panel.period_bar))
            self.assertFalse(panel._scroll.isAncestorOf(panel.period_30d_btn))
            # Rola o conteúdo para baixo e confirma que 7d/30d/All continua visível no topo
            vbar = panel._scroll.verticalScrollBar()
            vbar.setValue(vbar.maximum())
            QApplication.processEvents()
            self.assertTrue(panel.period_bar.isVisible())
            self.assertTrue(panel.period_30d_btn.isVisible())
            self.assertGreaterEqual(panel.period_30d_btn.geometry().height(), 20)
        finally:
            panel.close()
            panel.deleteLater()

        # 2) Dentro do CalendarView: period_bar acoplada na mesma faixa fixa de Calendar · Statistics
        cal = CalendarView()
        try:
            cal.resize(1440, 840)
            cal.show()
            QApplication.processEvents()
            self.assertTrue(cal.mode_bar.isAncestorOf(cal.stats_panel.period_bar))
            self.assertFalse(cal.stats_panel._scroll.isAncestorOf(cal.stats_panel.period_bar))
            self.assertFalse(cal.stats_panel.period_bar.isVisible())

            cal.show_statistics_mode()
            QApplication.processEvents()
            self.assertTrue(cal.stats_panel.period_bar.isVisible())
            self.assertTrue(cal.stats_panel.period_7d_btn.isVisible())
            self.assertTrue(cal.stats_panel.period_30d_btn.isVisible())
            self.assertTrue(cal.stats_panel.period_all_btn.isVisible())
            # Popula 3 baralhos e confirma que cabe sem corte em 1440x840 (área útil de 1440x900)
            cal.stats_panel.decks_widget.set_data(
                [
                    DeckMasteryStat(
                        deck_id=1, deck_name="Estatuto da UFMS", total_cards=20,
                        new_count=2, learning_count=3, review_count=5, mastered_count=10,
                        due_today=1, overdue_count=0, total_reviews=20, positive_reviews=19, accuracy=95.0,
                    ),
                    DeckMasteryStat(
                        deck_id=2, deck_name="Sistema Operacional", total_cards=15,
                        new_count=1, learning_count=2, review_count=4, mastered_count=8,
                        due_today=1, overdue_count=0, total_reviews=10, positive_reviews=10, accuracy=100.0,
                    ),
                    DeckMasteryStat(
                        deck_id=3, deck_name="Padrão", total_cards=5,
                        new_count=5, learning_count=0, review_count=0, mastered_count=0,
                        due_today=0, overdue_count=0, total_reviews=0, positive_reviews=0, accuracy=None,
                    ),
                ]
            )
            QApplication.processEvents()
            self.assertLessEqual(
                cal.stats_panel._content.sizeHint().height(),
                cal.stats_panel._scroll.viewport().height() + 12,
            )

            cal.show_calendar_mode()
            QApplication.processEvents()
            self.assertFalse(cal.stats_panel.period_bar.isVisible())
        finally:
            cal.close()
            cal.deleteLater()

    def test_forecast_peak_label_heatmap_aug_and_weekly_invariant(self) -> None:
        from mdnotes import i18n
        from mdnotes.activity_tracker import ActivitySegment
        from mdnotes.study_stats import build_study_dashboard
        from mdnotes.study_stats_panel import StudyStatsPanel

        # 1) Pico em índice ímpar (idx=13 -> Jan 12): deve aparecer no eixo X e omitir vizinho Jan 11
        today = date(2026, 12, 30)
        days_14 = [
            ForecastDay(today + timedelta(days=i), i, 6 if i == 13 else (1 if i in (0, 2) else 0), 0, ())
            for i in range(14)
        ]
        fc = ForecastChartWidget()
        try:
            fc.resize(460, 172)
            fc.set_data(days_14)
            labels = fc.axis_labels_rendered()
            self.assertEqual(labels[0], "Today")
            self.assertIn("Jan 12", labels)
            self.assertNotIn("Jan 11", labels)
        finally:
            fc.close()
            fc.deleteLater()

        # 2) Heatmap padrão compacto (16–18 semanas, células >= 13px, sem overlap) + Jul-Dec com Aug/Ago
        from mdnotes.study_stats import build_heatmap_series

        prev_lang = i18n.get_language()
        panel = StudyStatsPanel()
        try:
            panel.resize(1440, 900)
            panel.show()
            for lang, expected_sep, expected_aug in (
                (i18n.LANG_EN, "Sep", "Aug"),
                (i18n.LANG_PT_BR, "Set", "Ago"),
            ):
                i18n.set_language(lang)
                panel.retranslate_ui()
                panel.refresh(today=date(2026, 12, 30))
                QApplication.processEvents()
                hm = panel.heatmap_widget
                rects, month_marks, *_ = hm._compute_layout()
                num_days = len(rects)
                self.assertGreaterEqual(num_days, 112)  # >= 16 semanas
                self.assertLessEqual(num_days, 126)     # <= 18 semanas
                self.assertGreaterEqual(rects[0][0].width(), 13.0)
                rendered = [lbl for _x, lbl in month_marks]
                self.assertIn(expected_sep, rendered)
                for (x1, _), (x2, _) in zip(month_marks, month_marks[1:], strict=False):
                    self.assertGreaterEqual(x2 - x1, 24.0)

                # Também garante que em janela maior (168 dias Jul-Dec) Aug/Ago aparece sem overlap
                hm.set_series(build_heatmap_series(date(2026, 12, 30), 168, [], []))
                _r2, marks_168, *_ = hm._compute_layout()
                self.assertIn(expected_aug, [lbl for _x, lbl in marks_168])
                for (x1, _), (x2, _) in zip(marks_168, marks_168[1:], strict=False):
                    self.assertGreaterEqual(x2 - x1, 24.0)
        finally:
            i18n.set_language(prev_lang)
            panel.close()
            panel.deleteLater()

        # 3) Invariante 1-para-1 entre WeeklyConsistency e Heatmap (modo All) na semana atual
        segs = [
            ActivitySegment("2026-12-28", "2026-12-28T09:00:00-04:00", "2026-12-28T09:15:00-04:00", 900, "Notas"),
            ActivitySegment("2026-12-29", "2026-12-29T09:00:00-04:00", "2026-12-29T09:10:00-04:00", 600, "Notas"),
            # Quarta-feira abaixo do limiar (< 30s): inativa em AMBOS
            ActivitySegment("2026-12-30", "2026-12-30T09:00:00-04:00", "2026-12-30T09:00:10-04:00", 10, "Notas"),
        ]
        dash = build_study_dashboard([], [], [], [], activity_entries=segs, today=date(2026, 12, 30))
        assert dash.weekly is not None
        hm_by_day = {d.day: d for d in dash.heatmap.days}
        for wday in dash.weekly.days:
            if wday.date <= date(2026, 12, 30):
                hm_day = hm_by_day[wday.date]
                self.assertEqual(wday.active, hm_day.level_combined > 0, wday.date)
        self.assertEqual(dash.weekly.active_days, 2)

    def test_hero_readiness_numeral_scale_and_no_clipping(self) -> None:
        from PySide6.QtGui import QFont, QFontDatabase, QFontInfo

        from mdnotes import i18n
        from mdnotes.stats_widgets import EDITORIAL_SERIF_FAMILIES
        from mdnotes.study_stats_panel import StudyStatsPanel
        from mdnotes.theme import load_bundled_fonts, stylesheet

        load_bundled_fonts()
        available_families = set(QFontDatabase.families())
        has_serif_family = any(fam in available_families for fam in EDITORIAL_SERIF_FAMILIES)
        prev_lang = i18n.get_language()
        app = QApplication.instance()
        prev_qss = app.styleSheet() if isinstance(app, QApplication) else ""
        panel = StudyStatsPanel()
        try:
            # Título Statistics em serifa reta segura
            self.assertEqual(panel.page_title_label.text(), "Statistics")
            self.assertIn(panel.page_title_label.font().family(), EDITORIAL_SERIF_FAMILIES)
            self.assertFalse(panel.page_title_label.font().italic())

            # Régua com escala real 50%–100%
            self.assertEqual(
                panel.readiness_gauge.scale_labels(),
                ["50%", "60%", "70%", "80%", "90%", "100%"],
            )

            # Numeral herói e palavra editorial em serifa reta (sem itálico)
            hw = panel.hero_title_widget
            vfont = hw.value_font()
            wfont = hw.word_font()
            self.assertGreaterEqual(vfont.pixelSize(), 68)
            self.assertLessEqual(vfont.pixelSize(), 80)
            self.assertEqual(vfont.weight(), QFont.Weight.Normal)
            self.assertFalse(vfont.italic())
            self.assertEqual(vfont.styleHint(), QFont.StyleHint.Serif)
            self.assertLess(vfont.letterSpacing(), 0.0)

            self.assertGreaterEqual(wfont.pixelSize(), 24)
            self.assertLessEqual(wfont.pixelSize(), 34)
            self.assertEqual(wfont.weight(), QFont.Weight.Normal)
            self.assertFalse(wfont.italic())
            self.assertEqual(wfont.styleHint(), QFont.StyleHint.Serif)

            # KPIs da direita sem fonte monoespaçada forçada
            for kpi_row in (panel.kpi_due, panel.kpi_streak, panel.kpi_focus, panel.kpi_reviews):
                kpi_info = QFontInfo(kpi_row.value_label.font())
                self.assertFalse(kpi_info.fixedPitch())
                self.assertNotIn("mono", kpi_info.family().lower())

            for theme_key in (LIGHT, DARK, BLUE):
                pal = PALETTES[theme_key]
                if isinstance(app, QApplication):
                    app.setStyleSheet(stylesheet(pal))
                panel.apply_theme(pal)
                for lang in (i18n.LANG_EN, i18n.LANG_PT_BR):
                    i18n.set_language(lang)
                    panel.retranslate_ui()
                    for sample_val in ("96%", "—"):
                        panel.hero_value_label.setText(sample_val)
                        for rw, rh in ((1280, 720), (1440, 900)):
                            panel.resize(rw, rh)
                            panel.show()
                            QApplication.processEvents()
                            val_info = QFontInfo(hw.value_font())
                            self.assertFalse(val_info.fixedPitch())
                            self.assertNotIn("mono", val_info.family().lower())
                            self.assertFalse(hw.value_font().italic())
                            self.assertFalse(hw.word_font().italic())
                            self.assertEqual(hw.word_font().styleHint(), QFont.StyleHint.Serif)
                            if has_serif_family:
                                word_info = QFontInfo(hw.word_font())
                                self.assertFalse(word_info.italic())
                                self.assertNotIn("inter", word_info.family().lower())
                                self.assertNotIn("sans", word_info.family().lower())
                            # Baseline idêntica entre numeral e palavra editorial
                            val_by, word_by = hw.baseline_positions()
                            self.assertAlmostEqual(val_by, word_by, places=4)
                            # Gap limpo proporcional (12–18px) entre fim do numeral e palavra
                            gap = hw.value_word_gap()
                            self.assertGreaterEqual(gap, 12.0)
                            self.assertLessEqual(gap, 18.0)
                            # Sem clipping vertical ou horizontal
                            self.assertGreaterEqual(hw.height(), hw.sizeHint().height())
                            self.assertGreaterEqual(hw.width(), hw.sizeHint().width())
                            # Títulos CONSISTENCY e UPCOMING REVIEWS na mesma linha horizontal
                            cons_y = panel.heatmap_title.mapTo(panel, panel.heatmap_title.rect().topLeft()).y()
                            up_y = panel.forecast_title.mapTo(panel, panel.forecast_title.rect().topLeft()).y()
                            self.assertLessEqual(abs(cons_y - up_y), 1)
                            self.assertFalse(panel.grab().isNull())
        finally:
            i18n.set_language(prev_lang)
            if isinstance(app, QApplication):
                app.setStyleSheet(prev_qss)
            panel.close()
            panel.deleteLater()

    def test_lower_section_row_alignment_thin_bars_and_zero_history_track(self) -> None:
        from mdnotes import i18n
        from mdnotes.study_stats_panel import StudyStatsPanel

        prev_lang = i18n.get_language()
        panel = StudyStatsPanel()
        try:
            i18n.set_language(i18n.LANG_EN)
            panel.retranslate_ui()

            reviewed_deck = DeckMasteryStat(
                deck_id=1,
                deck_name="Lei 8112",
                total_cards=10,
                new_count=1,
                learning_count=2,
                review_count=3,
                mastered_count=4,
                due_today=2,
                overdue_count=0,
                total_reviews=12,
                positive_reviews=12,
                accuracy=100.0,
            )
            # Baralho sem histórico no período ("—"), mesmo com cards mastered antigos
            zero_history_deck = DeckMasteryStat(
                deck_id=2,
                deck_name="Padrão",
                total_cards=5,
                new_count=0,
                learning_count=0,
                review_count=0,
                mastered_count=5,
                due_today=0,
                overdue_count=0,
                total_reviews=0,
                positive_reviews=0,
                accuracy=None,
            )
            panel.decks_widget.set_data([reviewed_deck, zero_history_deck])
            panel.subjects_widget.set_data(
                [
                    SubjectStat("General", True, 1800, 30, 1, 70.0),
                    SubjectStat("lei8112", False, 780, 13, 0, 30.0),
                ]
            )

            # Microbarras 3px em ambos os lados
            self.assertEqual(panel.decks_widget.bar_height(), 3.0)
            self.assertEqual(panel.subjects_widget.bar_height(), 3.0)

            # Clareza dos rótulos + estado "—" sem pintar barra verde cheia
            self.assertEqual(panel.decks_widget.formatted_meta(reviewed_deck), "100% recall · 2 due")
            self.assertEqual(panel.decks_widget.formatted_meta(zero_history_deck), "— · 0 due")
            self.assertTrue(len(panel.decks_widget.bar_segments_for(reviewed_deck)) > 0)
            self.assertEqual(panel.decks_widget.bar_segments_for(zero_history_deck), [])

            # Alinhamento horizontal exato entre a 1ª linha de DECK MASTERY e TIME BY SUBJECT
            for rw, rh in ((1280, 720), (1440, 900)):
                panel.resize(rw, rh)
                panel.show()
                QApplication.processEvents()
                deck_row0_y = (
                    panel.decks_widget.mapTo(panel, panel.decks_widget.rect().topLeft()).y()
                    + panel.decks_widget.first_row_y()
                )
                subj_row0_y = (
                    panel.subjects_widget.mapTo(panel, panel.subjects_widget.rect().topLeft()).y()
                    + panel.subjects_widget.first_row_y()
                )
                self.assertLessEqual(abs(deck_row0_y - subj_row0_y), 1.0)
                self.assertFalse(panel.grab().isNull())

            # Em pt_BR o rótulo usa 'acerto' e 'pend.'
            i18n.set_language(i18n.LANG_PT_BR)
            panel.retranslate_ui()
            self.assertEqual(panel.decks_widget.formatted_meta(reviewed_deck), "100% acerto · 2 pend.")
        finally:
            i18n.set_language(prev_lang)
            panel.close()
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
