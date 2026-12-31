"""Testes de integração da tela Today, Onboarding in-window e Profile & Goals no Settings."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, QEvent, QSettings, Qt
from PySide6.QtGui import QFont, QFontMetrics, QKeyEvent
from PySide6.QtWidgets import QApplication, QDialog

from mdnotes import i18n, storage, theme
from mdnotes.settings_dialog import SETTINGS_TAB_PROFILE
from mdnotes.stats_widgets import EDITORIAL_SERIF_FAMILIES
from mdnotes.window import TAB_FLASHCARDS, TAB_NOTES, TAB_TODAY, MainWindow


class TodayAndOnboardingIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.workspace = self.root / "vault"
        self.workspace.mkdir()
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.settings.clear()
        self._prev_lang = i18n.get_language()
        i18n.set_language(i18n.LANG_EN)

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)
        self._tmp.cleanup()

    def _make_window(self, *, with_folder: bool = True) -> MainWindow:
        win = MainWindow(settings=self.settings)
        if with_folder:
            win.set_folder(self.workspace)
        win.resize(1280, 720)
        win.show()
        self.app.processEvents()
        return win

    def test_greeting_countdown_and_singular_plural_in_en_and_pt_br(self) -> None:
        win = self._make_window()
        try:
            tv = win.today_view
            # Sem nome, manhã (09:00)
            tv._now_provider = lambda: datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)
            tv.refresh()
            self.assertEqual(tv.greeting_label.text(), "Good morning.")
            self.assertNotIn(",", tv.greeting_label.text())
            self.assertEqual(tv.subtitle_label.text(), "All caught up for today.")
            self.assertIn("STREAK: 0 DAYS", tv.eyebrow_label.text())
            self.assertEqual(tv.footer_left_lbl.text(), "kuro-notes · Local notebook")

            # Com nome, tarde (14:00) + 1 card + 1 tarefa + meta 1 dia
            win.profile_store.update_profile(
                display_name="Carla",
                milestone_title="Exam",
                milestone_date="2026-12-31",
                daily_pomodoro_goal=5,
            )
            deck = win.flashcards_view.store.create_deck("Biology")
            win.flashcards_view.store.create_card(deck.id, "Q1", "A1")
            win.task_store.add_task("Read chapter 1", date="2026-12-30")
            tv._now_provider = lambda: datetime(2026, 12, 30, 14, 0, tzinfo=timezone.utc)
            tv.refresh()
            self.assertEqual(tv.greeting_label.text(), "Good afternoon, Carla.")
            self.assertEqual(
                tv.subtitle_label.text(),
                "You have 1 flashcard to review and 1 daily task pending today.",
            )
            self.assertEqual(tv.milestone_title_lbl.text(), "1 day until Exam")
            self.assertEqual(tv.footer_left_lbl.text(), "kuro-notes · Carla's notebook")

            # Noite (20:00), meta Hoje, depois passada
            win.profile_store.update_profile(milestone_date="2026-12-30")
            tv._now_provider = lambda: datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc)
            tv.refresh()
            self.assertEqual(tv.greeting_label.text(), "Good evening, Carla.")
            self.assertEqual(tv.milestone_title_lbl.text(), "Today: Exam")

            win.profile_store.update_profile(milestone_date="2026-12-28")
            tv.refresh()
            self.assertEqual(tv.milestone_title_lbl.text(), "Exam · 2 days ago")

            # Troca ao vivo para pt_BR
            win.set_language(i18n.LANG_PT_BR)
            self.app.processEvents()
            self.assertEqual(win.today_tab_btn.text(), "hoje")
            self.assertEqual(tv.greeting_label.text(), "Boa noite, Carla.")
            self.assertEqual(tv.milestone_title_lbl.text(), "Exam · há 2 dias")
            self.assertEqual(tv.footer_left_lbl.text(), "kuro-notes · Caderno de Carla")
            self.assertEqual(
                tv.subtitle_label.text(),
                "Você tem 1 flashcard para revisar e 1 tarefa diária pendente hoje.",
            )
        finally:
            win.cleanup()
            win.close()
            win.deleteLater()
            self.app.processEvents()

    def test_onboarding_in_window_zero_qdialogs_focus_trap_esc_and_submit(self) -> None:
        win = self._make_window(with_folder=False)
        try:
            # Boot interativo limpo (sem folder salvo) abre onboarding
            shown = win.maybe_show_onboarding(interactive=True)
            self.assertTrue(shown)
            self.app.processEvents()

            ov = win._onboarding_overlay
            self.assertTrue(ov.is_open)
            self.assertEqual(ov.findChildren(QDialog), [])
            self.assertNotIsInstance(ov, QDialog)
            self.assertIn(ov.title_label.font().family(), EDITORIAL_SERIF_FAMILIES)
            self.assertFalse(ov.title_label.font().italic())
            self.assertEqual(ov.title_label.font().weight(), QFont.Weight.Normal)

            # Focus trap interno
            focusables = ov._focusable_modal_widgets()
            self.assertGreaterEqual(len(focusables), 5)
            for _ in range(len(focusables) + 2):
                tab_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier
                )
                cur = QApplication.focusWidget() or focusables[0]
                QApplication.sendEvent(cur, tab_ev)
                self.app.processEvents()
                focused = QApplication.focusWidget()
                parent = focused.parentWidget() if focused is not None else None
                self.assertTrue(focused in focusables or parent in focusables)

            # Esc pula e marca onboarding_completed = True
            esc_ev = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
            )
            QApplication.sendEvent(ov, esc_ev)
            self.app.processEvents()
            self.assertFalse(ov.is_open)
            self.assertTrue(win.profile_store.profile.onboarding_completed)
            # Não reaparece no próximo boot
            self.assertFalse(win.maybe_show_onboarding(interactive=True))

            # Reabrir explicitamente, preencher e salvar atualiza Today ao vivo
            win.open_onboarding()
            self.app.processEvents()
            self.assertTrue(ov.is_open)
            ov.name_input.setText("Beatriz")
            ov.goal_input.setText("Board Exam")
            ov.date_check.setChecked(True)
            ov.date_edit.setDate(QDate(2027, 2, 10))
            ov.pomodoro_spin.setValue(6)
            ov.start_btn.click()
            self.app.processEvents()

            self.assertFalse(ov.is_open)
            self.assertEqual(win.active_tab, TAB_TODAY)
            self.assertEqual(win.profile_store.profile.display_name, "Beatriz")
            self.assertEqual(win.profile_store.profile.milestone_title, "Board Exam")
            self.assertEqual(win.profile_store.profile.milestone_date, "2027-02-10")
            self.assertEqual(win.profile_store.profile.daily_pomodoro_goal, 6)
            self.assertIn("Beatriz", win.today_view.greeting_label.text())
        finally:
            win.cleanup()
            win.close()
            win.deleteLater()
            self.app.processEvents()

    def test_existing_installation_skips_onboarding_silently(self) -> None:
        self.settings.setValue("folder", str(self.workspace))
        self.settings.sync()
        win = self._make_window(with_folder=False)
        try:
            self.assertFalse(win.maybe_show_onboarding(interactive=True))
            self.assertFalse(win._onboarding_overlay.is_open)
            self.assertTrue(win.profile_store.profile.onboarding_completed)
        finally:
            win.cleanup()
            win.close()
            win.deleteLater()
            self.app.processEvents()

    def test_today_view_review_daily_note_checkboxes_scratchpad_and_settings_live(self) -> None:
        win = self._make_window()
        try:
            # 1. Cria dois baralhos: "Constitutional" (3 due) e "Networks" (1 due)
            d1 = win.flashcards_view.store.create_deck("Constitutional")
            for i in range(3):
                win.flashcards_view.store.create_card(d1.id, f"Q{i}", f"A{i}")
            d2 = win.flashcards_view.store.create_deck("Networks")
            win.flashcards_view.store.create_card(d2.id, "Net Q", "Net A")

            # 2. Cria nota diária existente com checkboxes + texto extra
            today_iso = datetime.now().astimezone().date().isoformat()
            daily_path = storage.daily_note_path(self.workspace, today_iso)
            daily_path.parent.mkdir(parents=True, exist_ok=True)
            original_md = (
                f"# {today_iso}\n\n"
                "## Goals\n"
                "- [ ] Read article 5\n"
                "- [x] Solve 10 questions\n\n"
                "## Notes\n"
                "Preserve this note content.\n"
            )
            storage.write_note(daily_path, original_md)

            # 3. Registra 1 ciclo Pomodoro hoje
            win.pomodoro_log.record_focus_session(duration_minutes=25, target="Constitutional")

            # 4. Vai para aba Today
            win.today_tab_btn.click()
            self.app.processEvents()
            self.assertEqual(win.active_tab, TAB_TODAY)
            self.assertTrue(win.today_tab_btn.isChecked())
            tv = win.today_view

            # Prioriza o baralho com maior pendência ("Constitutional" = 3 cards)
            self.assertEqual(tv.study_deck_title_lbl.text(), "Constitutional")
            self.assertIn("3 flashcards pending", tv.study_pending_lbl.text())
            self.assertEqual(tv.review_btn_badge_lbl.text(), "3 cards")
            self.assertIn("1 of 4 cycles completed", tv.pomodoro_cycles_lbl.text())

            # Toggle de checkbox na nota diária atualiza o .md sem corromper o restante
            self.assertEqual(len(tv._task_checkboxes), 2)
            self.assertFalse(tv._task_checkboxes[0].isChecked())
            tv._task_checkboxes[0].click()
            self.app.processEvents()
            updated_md = storage.read_note(daily_path)
            self.assertIn("- [x] Read article 5\n", updated_md)
            self.assertIn("Preserve this note content.\n", updated_md)

            # Open daily note abre a nota existente sem sobrescrever
            tv.open_daily_note_btn.click()
            self.app.processEvents()
            self.assertEqual(win.active_tab, TAB_NOTES)
            self.assertEqual(win.active_pane.current.resolve(), daily_path.resolve())
            self.assertIn("Preserve this note content.", storage.read_note(daily_path))

            # Volta para Today e inicia revisão real
            win.set_active_tab(TAB_TODAY)
            self.app.processEvents()
            tv.start_review_btn.click()
            self.app.processEvents()
            self.assertEqual(win.active_tab, TAB_FLASHCARDS)
            self.assertTrue(win.flashcards_view.is_studying)
            self.assertEqual(win.flashcards_view.active_deck_id, d1.id)

            # Volta para Today, testa scratchpad + flush e Settings live update
            win.set_active_tab(TAB_TODAY)
            self.app.processEvents()
            tv.scratchpad_edit.setPlainText("- Check summary before dinner")
            tv.flush_scratchpad()
            self.assertEqual(
                win.profile_store.get_scratchpad(today_iso),
                "- Check summary before dinner",
            )
            self.assertEqual(tv.footer_right_lbl.text(), "Saved locally")

            # Editar Profile & Goals no Settings atualiza Today ao vivo
            win.open_settings(tab=SETTINGS_TAB_PROFILE)
            self.app.processEvents()
            so = win._settings_overlay
            self.assertTrue(so.is_open)
            self.assertEqual(so.active_tab, SETTINGS_TAB_PROFILE)
            so.display_name_input.setText("Daniel")
            so.milestone_title_input.setText("Bar Exam")
            so.milestone_date_check.setChecked(True)
            future_date = datetime.now().astimezone().date() + timedelta(days=10)
            so.milestone_date_edit.setDate(QDate(future_date.year, future_date.month, future_date.day))
            so.pomodoro_goal_spin.setValue(8)
            self.app.processEvents()

            self.assertIn("Daniel", tv.greeting_label.text())
            self.assertEqual(tv.milestone_title_lbl.text(), "10 days until Bar Exam")
            self.assertIn("1 of 8 cycles completed", tv.pomodoro_cycles_lbl.text())
            so.dismiss()
        finally:
            win.cleanup()
            win.close()
            win.deleteLater()
            self.app.processEvents()

    def test_today_themes_light_dark_blue_and_geometry(self) -> None:
        win = self._make_window()
        try:
            win.set_active_tab(TAB_TODAY)
            for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
                win.set_theme(theme_name)
                self.app.processEvents()
                qss = theme.stylesheet(theme.palette(theme_name))
                self.assertIn("QFrame#TodayStudyCard", qss)
                self.assertIn("QFrame#TodayScratchpadCard", qss)
                if theme_name == theme.BLUE:
                    self.assertIn("#1F3452", qss)
                elif theme_name == theme.DARK:
                    self.assertIn("#1E2128", qss)
                else:
                    self.assertIn("#FCFBF8", qss)

            for width, height in ((1280, 720), (1440, 900)):
                win.resize(width, height)
                self.app.processEvents()
                self.assertLessEqual(win.today_view.content_column.width(), 1040)
                self.assertIn(
                    win.today_view.greeting_label.font().family(),
                    EDITORIAL_SERIF_FAMILIES,
                )
                self.assertFalse(win.today_view.greeting_label.font().italic())
                self.assertEqual(win.today_view.findChildren(QDialog), [])
        finally:
            win.cleanup()
            win.close()
            self.app.processEvents()

    def test_today_editorial_layout_geometry_across_resolutions(self) -> None:
        win = self._make_window()
        try:
            deck = win.flashcards_view.store.create_deck("Constitutional")
            win.flashcards_view.store.create_card(deck.id, "Q1", "A1")
            win.set_active_tab(TAB_TODAY)
            self.app.processEvents()

            tv = win.today_view
            tv.study_footer_lbl.setText("Last review: yesterday · Current recall: 96%")

            # 1920x1080 com sidebars abertas: container editorial próximo de 980-1040px
            win.resize(1920, 1080)
            self.app.processEvents()
            col_w_1080 = tv.content_column.width()
            self.assertGreaterEqual(col_w_1080, 900)
            self.assertLessEqual(col_w_1080, 1060)
            self.assertEqual(tv.footer_divider.width(), col_w_1080)

            # Proporção ~58% / 42% entre colunas esquerda e direita
            total_cols = tv.left_column.width() + tv.right_column.width()
            left_ratio = tv.left_column.width() / total_cols
            self.assertGreaterEqual(left_ratio, 0.55)
            self.assertLessEqual(left_ratio, 0.61)

            # Scratchpad preenche a coluna direita e fica largo e equilibrado
            self.assertEqual(tv.scratchpad_card.width(), tv.right_column.width())
            self.assertGreater(tv.scratchpad_card.width(), tv.scratchpad_card.height())

            # Botão Start review session compacto (não ocupa 90%+ do card)
            self.assertLess(tv.start_review_btn.width(), int(tv.study_card.width() * 0.65))
            self.assertGreaterEqual(tv.start_review_btn.width(), 120)

            # Divisor vertical alinhado à altura real do bloco das 2 colunas (sem descer até o rodapé)
            self.assertEqual(tv.vertical_divider.height(), tv.body_container.height())
            self.assertLess(tv.vertical_divider.height(), tv.content_column.height() - 150)

            # 1280x720 e 1440x900: sem clipping nem overflow horizontal; recall em 1 linha em 1440/1920
            for width, height in ((1280, 720), (1440, 900), (1920, 1080)):
                win.resize(width, height)
                self.app.processEvents()
                vp_w = tv.scroll_area.viewport().width()
                self.assertLessEqual(tv.content_column.width(), vp_w)
                self.assertLessEqual(tv.content_column.width(), 1040)
                self.assertEqual(tv.scroll_area.horizontalScrollBar().maximum(), 0)
                self.assertEqual(tv.scratchpad_card.width(), tv.right_column.width())
                self.assertLess(tv.start_review_btn.width(), int(tv.study_card.width() * 0.80))

                if width >= 1440:
                    fm = QFontMetrics(tv.study_footer_lbl.font())
                    text_w = fm.horizontalAdvance(tv.study_footer_lbl.text())
                    self.assertLessEqual(text_w, tv.study_footer_lbl.width())
                    self.assertLessEqual(tv.study_footer_lbl.height(), fm.height() + 4)
        finally:
            win.cleanup()
            win.close()
            win.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
