"""Testes unitários para a feature de Daily Notes (Nota do Dia) integrada ao Calendário."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from mdnotes import storage, theme
from mdnotes.calendar_view import CalendarView
from mdnotes.tasks import TaskStore
from mdnotes.window import TAB_CALENDAR, TAB_NOTES, MainWindow


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _left_click_widget(widget) -> None:
    center = QPointF(widget.width() / 2.0, widget.height() / 2.0)
    event = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        center,
        center,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(event)


class DailyNoteStorageTests(unittest.TestCase):
    """Testes puros de formatação de data, criação com template e preservação de nota existente."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_format_daily_note_date_supports_date_datetime_qdate_and_iso_str(self) -> None:
        self.assertEqual(storage.format_daily_note_date(date(2026, 3, 5)), "2026-03-05")
        self.assertEqual(
            storage.format_daily_note_date(datetime(2026, 12, 20, 15, 30, 0)),
            "2026-12-20",
        )
        self.assertEqual(storage.format_daily_note_date(QDate(2026, 1, 9)), "2026-01-09")
        self.assertEqual(storage.format_daily_note_date("2026-07-04"), "2026-07-04")
        self.assertEqual(storage.format_daily_note_date("  2026-07-04  "), "2026-07-04")

    def test_format_daily_note_date_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            storage.format_daily_note_date("2026-7-4")
        with self.assertRaises(ValueError):
            storage.format_daily_note_date("2026-02-30")
        with self.assertRaises(ValueError):
            storage.format_daily_note_date("not-a-date")
        with self.assertRaises(ValueError):
            storage.format_daily_note_date(QDate())
        with self.assertRaises(TypeError):
            storage.format_daily_note_date(20260704)  # type: ignore[arg-type]

    def test_ensure_daily_note_creates_folder_and_expected_markdown_template(self) -> None:
        from mdnotes import i18n

        prev_lang = i18n.get_language()
        try:
            daily_dir = self.root / storage.DAILY_NOTES_DIR_NAME
            self.assertFalse(daily_dir.exists())

            # 1) Idioma EN -> títulos em inglês e zero vazamento PT-BR
            i18n.set_language(i18n.LANG_EN)
            note_en = storage.ensure_daily_note(self.root, date(2026, 4, 15))
            self.assertTrue(daily_dir.is_dir())
            self.assertEqual(note_en.resolve(), (daily_dir / "2026-04-15.md").resolve())
            self.assertTrue(note_en.is_file())
            content_en = storage.read_note(note_en)
            expected_en = (
                "# 2026-04-15\n"
                "\n"
                "## Daily goals\n"
                "- [ ] \n"
                "\n"
                "## Subjects / Reviews\n"
                "- \n"
                "\n"
                "## Notes\n"
            )
            self.assertEqual(content_en, expected_en)
            for pt_leak in ("Metas do dia", "Matérias / Revisões", "Anotações"):
                self.assertNotIn(pt_leak, content_en)

            # 2) Idioma pt_BR -> preserva títulos em português
            i18n.set_language(i18n.LANG_PT_BR)
            note_pt = storage.ensure_daily_note(self.root, date(2026, 4, 16))
            expected_pt = (
                "# 2026-04-16\n"
                "\n"
                "## Metas do dia\n"
                "- [ ] \n"
                "\n"
                "## Matérias / Revisões\n"
                "- \n"
                "\n"
                "## Anotações\n"
            )
            self.assertEqual(storage.read_note(note_pt), expected_pt)
        finally:
            i18n.set_language(prev_lang)

    def test_ensure_daily_note_does_not_overwrite_existing_file(self) -> None:
        from mdnotes import i18n

        prev_lang = i18n.get_language()
        try:
            daily_dir = self.root / storage.DAILY_NOTES_DIR_NAME
            daily_dir.mkdir(parents=True)
            existing = daily_dir / "2026-04-15.md"
            custom_content = "# 2026-04-15\n\nConteúdo já escrito pelo usuário.\n"
            existing.write_text(custom_content, encoding="utf-8")

            # Mesmo alternando idioma para EN ou pt_BR, o arquivo existente nunca é sobrescrito
            for lang in (i18n.LANG_EN, i18n.LANG_PT_BR):
                i18n.set_language(lang)
                returned = storage.ensure_daily_note(self.root, "2026-04-15")
                self.assertEqual(returned.resolve(), existing.resolve())
                self.assertEqual(storage.read_note(returned), custom_content)
        finally:
            i18n.set_language(prev_lang)

    def test_list_daily_note_dates_ignores_invalid_names_and_non_markdown(self) -> None:
        self.assertEqual(storage.list_daily_note_dates(None), set())
        self.assertEqual(storage.list_daily_note_dates(self.root), set())

        daily_dir = self.root / storage.DAILY_NOTES_DIR_NAME
        daily_dir.mkdir()
        (daily_dir / "2026-04-10.md").write_text("# 2026-04-10\n", encoding="utf-8")
        (daily_dir / "2026-04-11.md").write_text("# 2026-04-11\n", encoding="utf-8")
        (daily_dir / "2026-02-30.md").write_text("invalid date\n", encoding="utf-8")
        (daily_dir / "README.md").write_text("not a date\n", encoding="utf-8")
        (daily_dir / "2026-04-12.txt").write_text("not md\n", encoding="utf-8")

        self.assertEqual(
            storage.list_daily_note_dates(self.root),
            {"2026-04-10", "2026-04-11"},
        )


class DailyNotesCalendarUITests(unittest.TestCase):
    """Testes de integração entre CalendarView, indicador visual e MainWindow."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._widgets: list = []

    def tearDown(self) -> None:
        for w in reversed(self._widgets):
            try:
                if hasattr(w, "cleanup"):
                    w.cleanup()
                else:
                    if hasattr(w, "flashcards_view"):
                        w.flashcards_view.cleanup()
                    if hasattr(w, "drawing_view"):
                        w.drawing_view.cleanup()
                w.close()
                w.deleteLater()
            except Exception:
                pass
        self.app.processEvents()
        self.app.processEvents()
        self._tmp.cleanup()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_calendar_highlights_existing_daily_notes_and_emits_requests(self) -> None:
        workspace = self.root / "ws"
        workspace.mkdir()
        today = QDate.currentDate()
        today_iso = today.toString("yyyy-MM-dd")
        other_day = QDate(today.year(), today.month(), 15 if today.day() != 15 else 14)
        other_iso = other_day.toString("yyyy-MM-dd")

        storage.ensure_daily_note(workspace, other_iso)

        settings = QSettings(str(self.root / "cal_daily.ini"), QSettings.Format.IniFormat)
        task_store = TaskStore(settings=settings)
        cal = self._track(
            CalendarView(settings=settings, task_store=task_store, workspace_folder=workspace)
        )
        cal.resize(920, 620)
        cal.apply_theme(theme.palette(theme.LIGHT))

        self.assertTrue(cal.has_daily_note(other_iso))
        self.assertFalse(cal.has_daily_note(today_iso))

        target_cell = next(cell for cell in cal._cells if cell.date == other_day)
        today_cell = next(cell for cell in cal._cells if cell.date == today)
        self.assertTrue(target_cell.has_daily_note)
        self.assertFalse(today_cell.has_daily_note)

        requested: list[str] = []
        cal.dailyNoteRequested.connect(requested.append)

        _left_click_widget(target_cell)
        self.assertEqual(requested, [other_iso])

        cal.today_btn.click()
        self.assertEqual(requested, [other_iso, today_iso])

        # Renderiza offscreen em claro e escuro sem erros
        cal.grab()
        cal.apply_theme(theme.palette(theme.DARK))
        cal.grab()

    def test_main_window_opens_creates_and_preserves_daily_note_in_editor(self) -> None:
        workspace = self.root / "ws_main"
        workspace.mkdir()
        (workspace / "Inicial.md").write_text("# Inicial\n", encoding="utf-8")

        settings = QSettings(str(self.root / "mw_daily.ini"), QSettings.Format.IniFormat)
        win = self._track(MainWindow(settings=settings))
        win.resize(1100, 700)
        win.set_folder(workspace)
        self.app.processEvents()

        today = QDate.currentDate()
        today_iso = today.toString("yyyy-MM-dd")
        expected_today_path = workspace / "Daily" / f"{today_iso}.md"
        self.assertFalse(expected_today_path.exists())

        # Ir para o Calendário e clicar em "Hoje" cria e abre Daily/YYYY-MM-DD.md no editor
        win.set_active_tab(TAB_CALENDAR)
        win.calendar_view.today_btn.click()
        self.app.processEvents()

        self.assertEqual(win.active_tab, TAB_NOTES)
        self.assertTrue(expected_today_path.is_file())
        self.assertIsNotNone(win.active_pane.current)
        self.assertEqual(win.active_pane.current.resolve(), expected_today_path.resolve())
        self.assertTrue(win.calendar_view.has_daily_note(today_iso))
        self.assertEqual(
            storage.read_note(expected_today_path),
            storage.daily_note_template(today_iso),
        )

        # Abrir outro dia já existente não sobrescreve o conteúdo
        other_day = QDate(today.year(), today.month(), 10 if today.day() != 10 else 11)
        other_iso = other_day.toString("yyyy-MM-dd")
        other_path = workspace / "Daily" / f"{other_iso}.md"
        existing_body = f"# {other_iso}\n\nMinhas anotações preservadas.\n"
        other_path.write_text(existing_body, encoding="utf-8")

        win.set_active_tab(TAB_CALENDAR)
        self.assertTrue(win.calendar_view.has_daily_note(other_iso))
        other_cell = next(cell for cell in win.calendar_view._cells if cell.date == other_day)
        _left_click_widget(other_cell)
        self.app.processEvents()

        self.assertEqual(win.active_tab, TAB_NOTES)
        self.assertIsNotNone(win.active_pane.current)
        self.assertEqual(win.active_pane.current.resolve(), other_path.resolve())
        self.assertEqual(storage.read_note(other_path), existing_body)


if __name__ == "__main__":
    unittest.main()
