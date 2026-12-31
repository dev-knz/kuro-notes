"""Testes de integração ponta a ponta do Painel de Estatísticas e Heatmap na aba Calendário."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from mdnotes import i18n
from mdnotes.calendar_view import CalendarView
from mdnotes.flashcards.store import FlashcardStore
from mdnotes.pomodoro_log import PomodoroLogStore
from mdnotes.right_sidebar import MODE_FOCUS
from mdnotes.stats_widgets import METRIC_FOCUS, METRIC_REVIEWS
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES, stylesheet
from mdnotes.window import TAB_CALENDAR, TAB_NOTES, MainWindow


def _mouse_press(pos: QPointF) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


class StudyStatsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        i18n.set_language(i18n.LANG_EN)

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)

    def test_calendar_stats_switch_empty_state_heatmap_click_and_themes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            settings = QSettings(str(ws / "test.ini"), QSettings.Format.IniFormat)
            pomo = PomodoroLogStore(ws)
            fc = FlashcardStore(ws)
            view = CalendarView(
                settings=settings,
                flashcard_store=fc,
                workspace_folder=ws,
                pomodoro_log=pomo,
            )
            try:
                view.resize(1280, 720)
                view.show()
                QApplication.processEvents()

                # Preserva data selecionada ao alternar Calendário <-> Estatísticas
                target_iso = (date.today() - timedelta(days=2)).isoformat()
                view.select_date(target_iso)
                self.assertEqual(view.active_mode, "calendar")

                view.stats_mode_btn.click()
                QApplication.processEvents()
                self.assertEqual(view.active_mode, "stats")
                self.assertTrue(view.stats_mode_btn.isChecked())
                self.assertFalse(view.calendar_mode_btn.isChecked())

                # Base vazia: taxa de acerto exibe "—" e sem erros ao renderizar
                panel = view.stats_panel
                self.assertEqual(panel.kpi_accuracy.value_label.text(), "—")
                self.assertEqual(panel.kpi_focus.value_label.text(), "0m")
                self.assertEqual(panel.kpi_reviews.value_label.text(), "0")
                self.assertFalse(panel.grab().isNull())

                # Alterna métricas do heatmap, período e horizonte do forecast
                panel.hm_focus_btn.click()
                self.assertEqual(panel.heatmap_metric, METRIC_FOCUS)
                panel.hm_reviews_btn.click()
                self.assertEqual(panel.heatmap_metric, METRIC_REVIEWS)
                panel.period_7d_btn.click()
                self.assertEqual(panel.period_days, 7)
                panel.period_all_btn.click()
                self.assertIsNone(panel.period_days)
                panel.forecast_7d_btn.click()
                self.assertEqual(panel.forecast_days, 7)

                # Clicar em um dia no heatmap navega para aquela data no Calendário
                click_day = date.today() - timedelta(days=5)
                QApplication.processEvents()
                rect = panel.heatmap_widget.cell_rect_for_date(click_day)
                self.assertIsNotNone(rect)
                assert rect is not None
                panel.heatmap_widget.mousePressEvent(_mouse_press(rect.center()))
                QApplication.processEvents()

                self.assertEqual(view.active_mode, "calendar")
                self.assertEqual(view.selected_iso_date, click_day.isoformat())

                # Retranslate ao vivo en <-> pt_BR e coerência nos 3 temas + largura estreita
                view.show_statistics_mode()
                for theme_key in (LIGHT, DARK, BLUE):
                    p = PALETTES[theme_key]
                    qss = stylesheet(p)
                    self.assertIn("CalendarModeBtn", qss)
                    self.assertIn("StudyStatsFlatBtn", qss)
                    view.apply_theme(p)
                    for rw, rh in ((1440, 900), (1280, 720), (680, 720)):
                        view.resize(rw, rh)
                        QApplication.processEvents()
                        self.assertFalse(panel.grab().isNull())

                i18n.set_language(i18n.LANG_PT_BR)
                view.retranslate_ui()
                self.assertEqual(view.calendar_mode_btn.text(), "Calendário")
                self.assertEqual(view.stats_mode_btn.text(), "Estatísticas")
                self.assertEqual(panel.heatmap_title.text(), "CONSTÂNCIA")
                self.assertEqual(panel.subjects_title.text(), "TEMPO POR MATÉRIA")
                self.assertEqual(panel.decks_title.text(), "DOMÍNIO DOS BARALHOS")
                self.assertEqual(panel.forecast_title.text(), "PRÓXIMAS REVISÕES")

                i18n.set_language(i18n.LANG_EN)
                view.retranslate_ui()
                self.assertEqual(view.calendar_mode_btn.text(), "Calendar")
                self.assertEqual(view.stats_mode_btn.text(), "Statistics")
                self.assertEqual(panel.heatmap_title.text(), "CONSISTENCY")
            finally:
                view.close()
                view.deleteLater()
                fc.close()

    def test_pomodoro_completion_flashcard_review_and_command_palette_live_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            subj_dir = ws / "Matemática"
            subj_dir.mkdir(parents=True, exist_ok=True)
            note = subj_dir / "integrais.md"
            note.write_text("# Integrais\n", encoding="utf-8")

            settings = QSettings(str(ws / "win.ini"), QSettings.Format.IniFormat)
            win = MainWindow(settings=settings)
            try:
                win.resize(1360, 820)
                win.set_folder(ws)
                win.open_note(note)
                QApplication.processEvents()

                # 1) Comando na Command Palette abre diretamente a visão de Estatísticas
                cmds = {c.command_id: c for c in win._build_palette_commands()}
                self.assertIn("calendar.study_stats", cmds)
                self.assertEqual(cmds["calendar.study_stats"].title, "Open Study Statistics")
                win.set_active_tab(TAB_NOTES)
                cmds["calendar.study_stats"].callback()
                QApplication.processEvents()
                self.assertEqual(win._active_tab, TAB_CALENDAR)
                self.assertEqual(win.calendar_view.active_mode, "stats")

                # 2) Concluir sessão de Pomodoro atualiza automaticamente o painel
                win.set_active_tab(TAB_NOTES)
                win.open_note(note)
                win.calendar_view.show_statistics_mode()
                win._on_pomodoro_phase_finished(MODE_FOCUS, 1)
                QApplication.processEvents()

                data_after_pomo = win.calendar_view.stats_panel.last_data
                self.assertIsNotNone(data_after_pomo)
                assert data_after_pomo is not None
                self.assertGreater(data_after_pomo.period_focus_minutes, 0)
                self.assertEqual(data_after_pomo.heatmap.current_streak, 1)
                self.assertTrue(any(s.subject == "Matemática" for s in data_after_pomo.subjects))

                # 3) Avaliar flashcard atualiza taxa de acerto, revisões e previsão automaticamente
                deck = win.flashcards_view.store.create_deck("Cálculo")
                win.flashcards_view.store.create_card(deck.id, "∫ cos(x) dx", "sin(x) + C")
                win.flashcards_view.store.create_card(deck.id, "∫ 1/x dx", "ln|x| + C")
                win.flashcards_view.start_study(deck.id)
                win.flashcards_view.reveal_answer()
                win.flashcards_view.rate_current_card(4, now=datetime.now().astimezone())
                QApplication.processEvents()

                data_after_fc = win.calendar_view.stats_panel.last_data
                self.assertIsNotNone(data_after_fc)
                assert data_after_fc is not None
                self.assertEqual(data_after_fc.period_reviews, 1)
                self.assertAlmostEqual(data_after_fc.period_accuracy or 0.0, 100.0, places=1)
                self.assertEqual(win.calendar_view.stats_panel.kpi_accuracy.value_label.text(), "100%")
                self.assertEqual(data_after_fc.forecast[0].due_count, 1)
                self.assertEqual(data_after_fc.forecast[4].due_count, 1)
            finally:
                win.cleanup()
                win.close()
                win.deleteLater()
                QApplication.processEvents()
                QApplication.processEvents()

    def test_idle_aware_active_time_populates_stats_without_pomodoro_and_deduplicates(self) -> None:
        from mdnotes.activity_tracker import ActiveStudyTracker

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tz = datetime.now().astimezone().tzinfo
            today_noon = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)

            # Simula 10 min de atividade em 'lei8112' e 5 min em 'redes' SEM Pomodoro
            tracker = ActiveStudyTracker(ws, idle_timeout_s=300.0, flush_interval_s=3600.0)
            tracker.record_activity("lei8112/artigos", ts=today_noon)
            tracker.record_activity("lei8112/artigos", ts=today_noon + timedelta(minutes=5))
            tracker.record_activity("lei8112/artigos", ts=today_noon + timedelta(minutes=10))
            tracker.record_activity("redes/roteamento", ts=today_noon + timedelta(minutes=10))
            tracker.record_activity("redes/roteamento", ts=today_noon + timedelta(minutes=15))
            tracker.flush(ts=today_noon + timedelta(minutes=15))

            # Recarrega em um CalendarView novo (lendo direto do disco)
            settings = QSettings(str(ws / "stats.ini"), QSettings.Format.IniFormat)
            pomo = PomodoroLogStore(ws)
            fc = FlashcardStore(ws)
            reloaded_tracker = ActiveStudyTracker(ws)
            view = CalendarView(
                settings=settings,
                flashcard_store=fc,
                workspace_folder=ws,
                pomodoro_log=pomo,
                activity_tracker=reloaded_tracker,
            )
            try:
                view.resize(1360, 820)
                view.show_statistics_mode()
                view.stats_panel.refresh(now=today_noon + timedelta(minutes=20))
                QApplication.processEvents()

                data = view.stats_panel.last_data
                self.assertIsNotNone(data)
                assert data is not None
                self.assertEqual(data.period_focus_minutes, 15)
                self.assertEqual(data.period_focus_sessions, 0)
                self.assertEqual(view.stats_panel.kpi_focus.value_label.text(), "15m")
                self.assertEqual(view.stats_panel.kpi_focus.sub_label.text(), "0 pomodoros")
                self.assertEqual(data.heatmap.days[-1].focus_minutes, 15)
                by_subj = {s.subject: s.focus_minutes for s in data.subjects}
                self.assertEqual(by_subj["lei8112"], 10)
                self.assertEqual(by_subj["redes"], 5)

                # Troca para pt_BR e verifica subtítulo e 3 temas
                i18n.set_language(i18n.LANG_PT_BR)
                view.retranslate_ui()
                self.assertEqual(view.stats_panel.kpi_focus.value_label.text(), "15m")
                self.assertEqual(view.stats_panel.kpi_focus.sub_label.text(), "0 pomodoros")
                for theme_key in (LIGHT, DARK, BLUE):
                    view.apply_theme(PALETTES[theme_key])
                    self.assertFalse(view.stats_panel.grab().isNull())

                # Adiciona Pomodoro sobreposto exatamente em 12:00..12:25 (25 min) -> não duplica os 15m!
                pomo.record_focus_session(
                    duration_minutes=25,
                    target="lei8112/artigos",
                    now=today_noon + timedelta(minutes=25),
                )
                view.stats_panel.refresh(now=today_noon + timedelta(minutes=30))
                data2 = view.stats_panel.last_data
                assert data2 is not None
                self.assertEqual(data2.period_focus_minutes, 25)
                self.assertEqual(data2.period_focus_sessions, 1)
                self.assertEqual(data2.period_active_seconds, 0)
                self.assertEqual(tz, today_noon.tzinfo)
            finally:
                view.close()
                view.deleteLater()
                fc.close()

    def test_editorial_cta_review_weekly_click_and_strict_i18n_isolation(self) -> None:
        from mdnotes.window import TAB_FLASHCARDS

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            settings = QSettings(str(ws / "cta.ini"), QSettings.Format.IniFormat)
            win = MainWindow(settings=settings)
            try:
                win.resize(1440, 900)
                win.set_folder(ws)
                win.set_active_tab(TAB_CALENDAR)
                win.calendar_view.show_statistics_mode()
                QApplication.processEvents()

                panel = win.calendar_view.stats_panel

                # Sem cards pendentes: CTA desabilitado com "All caught up" em EN
                self.assertFalse(panel.review_cta_btn.isEnabled())
                self.assertEqual(panel.review_cta_btn.text(), "All caught up")
                self.assertEqual(panel.readiness_kicker.text(), "READINESS")
                self.assertEqual(panel.hero_word_label.text(), "recall")
                self.assertEqual(panel.saved_locally_label.text(), "Saved locally")

                # Adiciona 2 cards pendentes -> CTA habilita ("Review 2") com estimativa
                deck = win.flashcards_view.store.create_deck("Redes")
                win.flashcards_view.store.create_card(deck.id, "TCP?", "Orientado a conexão")
                win.flashcards_view.store.create_card(deck.id, "UDP?", "Sem conexão")
                panel.refresh()
                QApplication.processEvents()

                self.assertTrue(panel.review_cta_btn.isEnabled())
                self.assertEqual(panel.review_cta_btn.text(), "Review 2")
                self.assertIn("min", panel.pace_label.text())

                # Troca ao vivo para pt_BR: zero vazamento de "due" ou inglês
                i18n.set_language(i18n.LANG_PT_BR)
                win.retranslate_ui()
                QApplication.processEvents()
                self.assertEqual(panel.readiness_kicker.text(), "PRONTIDÃO")
                self.assertEqual(panel.hero_word_label.text(), "acerto")
                self.assertEqual(panel.review_cta_btn.text(), "Revisar 2")
                self.assertEqual(panel.saved_locally_label.text(), "Salvo localmente")
                self.assertNotIn("due", panel.decks_widget._due_suffix.casefold())

                # Troca de volta para EN (padrão)
                i18n.set_language(i18n.LANG_EN)
                win.retranslate_ui()
                QApplication.processEvents()
                self.assertEqual(panel.review_cta_btn.text(), "Review 2")
                self.assertNotIn("Tempo ativo", panel.kpi_focus.title_label.text())
                self.assertNotIn("Salvo localmente", panel.saved_locally_label.text())

                # Clicar numa pílula semanal abre a data exata no Calendário
                pill_rect = panel.weekly_widget.pill_rect_for_index(0)
                self.assertIsNotNone(pill_rect)
                assert pill_rect is not None
                expected_monday = panel.last_data.weekly.days[0].date  # type: ignore[union-attr]
                panel.weekly_widget.mousePressEvent(_mouse_press(pill_rect.center()))
                QApplication.processEvents()
                self.assertEqual(win.calendar_view.active_mode, "calendar")
                self.assertEqual(win.calendar_view.selected_iso_date, expected_monday.isoformat())

                # Volta às Estatísticas e clica no botão ▶ Review 2 -> abre Flashcards em revisão!
                win.calendar_view.show_statistics_mode()
                QApplication.processEvents()
                panel.review_cta_btn.click()
                QApplication.processEvents()
                self.assertEqual(win._active_tab, TAB_FLASHCARDS)
                self.assertTrue(win.flashcards_view.is_studying)
            finally:
                win.cleanup()
                win.close()


if __name__ == "__main__":
    unittest.main()
