"""Testes unitários para o log de sessões do Pomodoro e resumo semanal no Calendário."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QDate, QSettings
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, theme
from mdnotes.calendar_view import CalendarView
from mdnotes.flashcards.scheduler import Rating
from mdnotes.flashcards.store import FlashcardStore
from mdnotes.pomodoro_log import (
    DEFAULT_TARGET,
    LOG_FILENAME,
    METADATA_DIR_NAME,
    PomodoroLogStore,
    format_focus_duration,
)
from mdnotes.right_sidebar import MODE_FOCUS, MODE_LONG_BREAK, MODE_SHORT_BREAK
from mdnotes.tasks import TaskStore
from mdnotes.window import TAB_CALENDAR, TAB_FLASHCARDS, MainWindow


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class PomodoroLogStoreTests(unittest.TestCase):
    """Testes puros de persistência JSONL e agregação diária/semanal por alvo."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)
        self.store = PomodoroLogStore(self.workspace)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_format_focus_duration(self) -> None:
        self.assertEqual(format_focus_duration(0), "0m")
        self.assertEqual(format_focus_duration(-5), "0m")
        self.assertEqual(format_focus_duration(25), "25m")
        self.assertEqual(format_focus_duration(60), "1h")
        self.assertEqual(format_focus_duration(75), "1h 15m")
        self.assertEqual(format_focus_duration(125), "2h 5m")

    def test_record_and_list_sessions_with_default_target(self) -> None:
        detached = PomodoroLogStore()
        self.assertIsNone(detached.record_focus_session(duration_minutes=25, target="Redes"))
        self.assertEqual(detached.list_sessions(), [])

        now = datetime(2026, 12, 20, 10, 15, 0, tzinfo=timezone.utc)
        s1 = self.store.record_focus_session(duration_minutes=25, target="Redes/TCP", now=now)
        s2 = self.store.record_focus_session(duration_minutes=30, target="", now=now)

        self.assertIsNotNone(s1)
        self.assertIsNotNone(s2)
        expected_log = self.workspace / METADATA_DIR_NAME / LOG_FILENAME
        self.assertIsNotNone(self.store.log_path)
        self.assertEqual(self.store.log_path.resolve(), expected_log.resolve())
        self.assertTrue(expected_log.is_file())

        sessions = self.store.list_sessions()
        self.assertEqual(len(sessions), 2)
        self.assertEqual(sessions[0].date, "2026-12-20")
        self.assertEqual(sessions[0].duration_minutes, 25)
        self.assertEqual(sessions[0].target, "Redes/TCP")
        self.assertEqual(sessions[1].target, DEFAULT_TARGET)

    def test_daily_and_weekly_aggregation_ranks_targets_and_excludes_old_entries(self) -> None:
        base_today = datetime(2026, 12, 20, 14, 0, 0, tzinfo=timezone.utc)
        # Hoje: 2 ciclos (25m Redes + 25m Cálculo)
        self.store.record_focus_session(duration_minutes=25, target="Redes", now=base_today)
        self.store.record_focus_session(duration_minutes=25, target="Cálculo", now=base_today)
        # 2 dias atrás: 50m Redes
        self.store.record_focus_session(
            duration_minutes=50, target="Redes", now=base_today - timedelta(days=2)
        )
        # 6 dias atrás (dentro dos últimos 7 dias inclusive): 20m Geral
        self.store.record_focus_session(
            duration_minutes=20, target=None, now=base_today - timedelta(days=6)
        )
        # 7 dias atrás (fora da janela de 7 dias): 45m Antigo
        self.store.record_focus_session(
            duration_minutes=45, target="Antigo", now=base_today - timedelta(days=7)
        )

        # Linha corrompida no JSONL deve ser ignorada silenciosamente
        assert self.store.log_path is not None
        with self.store.log_path.open("a", encoding="utf-8") as fh:
            fh.write("{invalid-json\n")

        by_date = self.store.minutes_by_date()
        self.assertEqual(by_date["2026-12-20"], 50)
        self.assertEqual(by_date["2026-12-18"], 50)
        self.assertEqual(by_date["2026-12-14"], 20)
        self.assertEqual(by_date["2026-12-13"], 45)

        summary = self.store.summarize(days=7, top_n=3, today=date(2026, 12, 20))
        self.assertEqual(summary.today_minutes, 50)
        self.assertEqual(summary.today_cycles, 2)
        self.assertEqual(summary.week_minutes, 120)
        self.assertEqual(summary.week_cycles, 4)
        self.assertEqual(
            summary.top_targets,
            (("Redes", 75), ("Cálculo", 25), (DEFAULT_TARGET, 20)),
        )


class PomodoroCalendarIntegrationTests(unittest.TestCase):
    """Testes de integração entre Pomodoro, MainWindow e resumo semanal no Calendário."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def setUp(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._widgets: list = []
        self._stores: list[FlashcardStore] = []

    def tearDown(self) -> None:
        i18n.set_language(i18n.DEFAULT_LANGUAGE)
        for w in reversed(self._widgets):
            try:
                if hasattr(w, "flashcards_view"):
                    w.flashcards_view.cleanup()
                if hasattr(w, "drawing_view"):
                    w.drawing_view.cleanup()
                w.close()
                w.deleteLater()
            except Exception:
                pass
        for s in self._stores:
            s.close()
        self.app.processEvents()
        self._tmp.cleanup()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_main_window_logs_only_focus_cycles_with_active_context(self) -> None:
        workspace = self.root / "ws"
        (workspace / "Redes").mkdir(parents=True)
        note_path = workspace / "Redes" / "TCP.md"
        note_path.write_text("# TCP\n", encoding="utf-8")

        settings = QSettings(str(self.root / "mw_pomo.ini"), QSettings.Format.IniFormat)
        win = self._track(MainWindow(settings=settings))
        win.resize(1100, 700)
        win.set_folder(workspace)
        win.open_note(note_path)
        self.app.processEvents()

        # Pausas NÃO devem gerar registro
        win.right_sidebar.pomodoroPhaseFinished.emit(MODE_SHORT_BREAK, 0)
        win.right_sidebar.pomodoroPhaseFinished.emit(MODE_LONG_BREAK, 0)
        self.assertEqual(win.pomodoro_log.list_sessions(), [])

        # Ciclo de foco com nota ativa grava o caminho relativo sem extensão
        win.right_sidebar.pomodoroPhaseFinished.emit(MODE_FOCUS, 1)
        sessions = win.pomodoro_log.list_sessions()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].target, "Redes/TCP")
        self.assertEqual(
            sessions[0].duration_minutes,
            win.right_sidebar.pomodoro_duration_minutes(MODE_FOCUS),
        )

        # Ciclo de foco estudando um baralho de Flashcards grava o nome do baralho
        deck = win.flashcards_view.store.create_deck("Direito Constitucional")
        win.flashcards_view.store.create_card(deck.id, "Art. 5º?", "Direitos fundamentais")
        win.open_flashcard_deck_study(deck.id)
        self.app.processEvents()
        self.assertEqual(win.active_tab, TAB_FLASHCARDS)

        win.right_sidebar.pomodoroPhaseFinished.emit(MODE_FOCUS, 2)
        sessions = win.pomodoro_log.list_sessions()
        self.assertEqual(len(sessions), 2)
        self.assertEqual(sessions[1].target, "Direito Constitucional")

        # Ao abrir a aba Calendário, o resumo semanal reflete os 2 ciclos e alvos
        win.set_active_tab(TAB_CALENDAR)
        self.app.processEvents()
        self.assertIn("50m", win.calendar_view.summary_today_label.text())
        self.assertIn("2 cycles", win.calendar_view.summary_today_label.text())
        self.assertIn("Redes/TCP", win.calendar_view.summary_targets_label.text())
        self.assertIn("Direito Constitucional", win.calendar_view.summary_targets_label.text())

    def test_calendar_weekly_summary_flashcards_and_day_tooltip(self) -> None:
        workspace = self.root / "ws_cal"
        workspace.mkdir()

        pomo_log = PomodoroLogStore(workspace)
        fc_store = FlashcardStore(workspace)
        self._stores.append(fc_store)

        now_local = datetime.now().astimezone()
        today_qdate = QDate.currentDate()
        today_iso = today_qdate.toString("yyyy-MM-dd")

        pomo_log.record_focus_session(duration_minutes=25, target="Matemática", now=now_local)
        pomo_log.record_focus_session(
            duration_minutes=35, target="Matemática", now=now_local - timedelta(days=1)
        )

        deck = fc_store.create_deck("Física", now=now_local - timedelta(days=2))
        c1 = fc_store.create_card(deck.id, "F = ?", "m·a", now=now_local - timedelta(days=2))
        c2 = fc_store.create_card(deck.id, "v = ?", "d/t", now=now_local - timedelta(days=2))
        fc_store.review_card(c1.id, Rating.GOOD, now=now_local)
        fc_store.review_card(c2.id, Rating.EASY, now=now_local - timedelta(days=2))

        settings = QSettings(str(self.root / "cal_summary.ini"), QSettings.Format.IniFormat)
        task_store = TaskStore(settings=settings)
        cal = self._track(
            CalendarView(
                settings=settings,
                task_store=task_store,
                flashcard_store=fc_store,
                workspace_folder=workspace,
                pomodoro_log=pomo_log,
            )
        )
        cal.resize(920, 620)
        cal.apply_theme(theme.palette(theme.LIGHT))

        self.assertEqual(cal.focus_minutes_for_date(today_iso), 25)
        self.assertEqual(cal.summary_active_label.text(), "Active today: 0m")
        self.assertEqual(cal.summary_today_label.text(), "Pomodoro: 25m (1 cycle)")
        self.assertEqual(cal.summary_week_label.text(), "Last 7 days: 1h (2 cycles)")
        self.assertEqual(cal.summary_flashcards_label.text(), "Reviewed: 1 today · 2 (7d)")
        self.assertIn("Matemática (1h)", cal.summary_targets_label.text())

        today_cell = next(cell for cell in cal._cells if cell.date == today_qdate)
        self.assertEqual(today_cell.focus_minutes, 25)
        self.assertIn("Focus: 25m", today_cell.toolTip())

        # Troca para PT-BR atualiza resumo e tooltip
        i18n.set_language(i18n.LANG_PT_BR)
        cal.retranslate_ui()
        self.assertEqual(cal.summary_active_label.text(), "Ativo hoje: 0m")
        self.assertEqual(cal.summary_today_label.text(), "Pomodoro: 25m (1 ciclo)")
        self.assertEqual(cal.summary_week_label.text(), "Últimos 7 dias: 1h (2 ciclos)")
        self.assertEqual(cal.summary_flashcards_label.text(), "Revisados: 1 hoje · 2 (7d)")
        self.assertIn("Foco: 25m", today_cell.toolTip())

        cal.grab()
        cal.apply_theme(theme.palette(theme.DARK))
        cal.grab()


if __name__ == "__main__":
    unittest.main()
