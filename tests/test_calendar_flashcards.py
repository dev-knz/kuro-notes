"""Testes unitários para a integração da previsão de revisões de flashcards no Calendário."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QDate, QSettings
from PySide6.QtWidgets import QApplication

from mdnotes import theme
from mdnotes.calendar_view import (
    CalendarView,
    _ReviewDeckRowWidget,
    format_cell_review_label,
    format_deck_review_row,
)
from mdnotes.flashcards.scheduler import Rating
from mdnotes.flashcards.store import DeckReviewSummary, FlashcardStore
from mdnotes.tasks import TaskStore
from mdnotes.window import TAB_CALENDAR, TAB_FLASHCARDS, MainWindow


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class ScheduledReviewsGroupingTests(unittest.TestCase):
    """Testes puros de agrupamento de revisões por data e baralho no FlashcardStore."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)
        self.store = FlashcardStore(self.workspace)
        self.today_dt = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_empty_store_without_workspace_returns_empty_dict(self) -> None:
        detached = FlashcardStore()
        self.assertEqual(detached.scheduled_reviews_by_date(now=self.today_dt), {})

    def test_groups_overdue_new_today_and_future_by_date_and_deck(self) -> None:
        d_redes = self.store.create_deck("redes", now=self.today_dt - timedelta(days=10))
        d_so = self.store.create_deck("sistemas", now=self.today_dt - timedelta(days=10))

        # 1) Card vencido há 3 dias em 'redes' (revisado há 4 dias com intervalo de 1 dia -> due -3d)
        c_overdue_1 = self.store.create_card(
            d_redes.id, "O que é TCP?", "Protocolo confiável", now=self.today_dt - timedelta(days=5)
        )
        # Gradua com EASY há 7 dias -> due_at = -3 dias
        self.store.review_card(c_overdue_1.id, Rating.EASY, now=self.today_dt - timedelta(days=7))

        # 2) Card vencido ontem em 'redes' (EASY há 5 dias -> due_at = -1 dia)
        c_overdue_2 = self.store.create_card(
            d_redes.id, "O que é UDP?", "Sem conexão", now=self.today_dt - timedelta(days=6)
        )
        self.store.review_card(c_overdue_2.id, Rating.EASY, now=self.today_dt - timedelta(days=5))

        # 3) Card novo criado há 2 dias em 'redes' -> entra em hoje (não atrasado)
        self.store.create_card(
            d_redes.id, "Porta DNS?", "53", now=self.today_dt - timedelta(days=2)
        )

        # 4) Card vencendo hoje em 'sistemas' (EASY há 4 dias -> due_at = hoje)
        c_today_so = self.store.create_card(
            d_so.id, "O que é deadlock?", "Espera circular", now=self.today_dt - timedelta(days=5)
        )
        self.store.review_card(c_today_so.id, Rating.EASY, now=self.today_dt - timedelta(days=4))

        # 5) Card agendado para +4 dias em 'redes' (EASY hoje -> due_at = +4 dias)
        c_future_redes = self.store.create_card(
            d_redes.id, "Porta HTTPS?", "443", now=self.today_dt
        )
        self.store.review_card(c_future_redes.id, Rating.EASY, now=self.today_dt)

        # 6) Dois cards agendados para +4 dias em 'sistemas'
        for idx in range(2):
            c_fut = self.store.create_card(
                d_so.id, f"Pergunta SO {idx}", f"Resposta {idx}", now=self.today_dt
            )
            self.store.review_card(c_fut.id, Rating.EASY, now=self.today_dt)

        # 7) Card agendado para amanhã (+1 dia) em 'sistemas' (GOOD 2x no aprendizado -> +1 dia)
        c_tomorrow = self.store.create_card(
            d_so.id, "Paginação?", "Divisão em frames", now=self.today_dt
        )
        self.store.review_card(c_tomorrow.id, Rating.GOOD, now=self.today_dt)
        self.store.review_card(c_tomorrow.id, Rating.GOOD, now=self.today_dt)

        grouped = self.store.scheduled_reviews_by_date(now=self.today_dt)

        # Datas passadas não devem aparecer; atrasados são somados ao dia de hoje
        self.assertNotIn("2026-12-08", grouped)
        self.assertNotIn("2026-12-10", grouped)

        # Hoje (2026-12-11): redes (3 cards, 2 atrasados) seguido de sistemas (1 card, 0 atrasados)
        today_list = grouped["2026-12-11"]
        self.assertEqual(
            today_list,
            [
                DeckReviewSummary(deck_id=d_redes.id, deck_name="redes", count=3, overdue_count=2),
                DeckReviewSummary(deck_id=d_so.id, deck_name="sistemas", count=1, overdue_count=0),
            ],
        )

        # Amanhã (2026-12-12): exatamente 1 card em sistemas
        self.assertEqual(
            grouped["2026-12-12"],
            [DeckReviewSummary(deck_id=d_so.id, deck_name="sistemas", count=1, overdue_count=0)],
        )

        # +4 dias (2026-12-15): sistemas (2) antes de redes (1) por ordem decrescente de contagem
        self.assertEqual(
            grouped["2026-12-15"],
            [
                DeckReviewSummary(deck_id=d_so.id, deck_name="sistemas", count=2, overdue_count=0),
                DeckReviewSummary(deck_id=d_redes.id, deck_name="redes", count=1, overdue_count=0),
            ],
        )

    def test_reviewing_card_moves_it_from_today_to_future_date(self) -> None:
        deck = self.store.create_deck("algoritmos", now=self.today_dt)
        card = self.store.create_card(deck.id, "Complexidade merge sort?", "O(n log n)", now=self.today_dt)

        before = self.store.scheduled_reviews_by_date(now=self.today_dt)
        self.assertEqual(before["2026-12-11"][0].count, 1)
        self.assertNotIn("2026-12-15", before)

        self.store.review_card(card.id, Rating.EASY, now=self.today_dt)

        after = self.store.scheduled_reviews_by_date(now=self.today_dt)
        self.assertNotIn("2026-12-11", after)
        self.assertEqual(after["2026-12-15"][0].count, 1)

    def test_label_formatters(self) -> None:
        self.assertEqual(format_cell_review_label([]), "")
        single = [DeckReviewSummary(deck_id=1, deck_name="redes", count=12)]
        self.assertEqual(format_cell_review_label(single), "redes · 12")
        self.assertEqual(format_deck_review_row(single[0]), "redes — 12 cards")
        self.assertEqual(
            format_deck_review_row(DeckReviewSummary(deck_id=2, deck_name="redes", count=1)),
            "redes — 1 card",
        )

        multi = [
            DeckReviewSummary(deck_id=1, deck_name="redes", count=10),
            DeckReviewSummary(deck_id=2, deck_name="sistemas", count=5),
        ]
        self.assertEqual(format_cell_review_label(multi), "15 cards")


class CalendarFlashcardsUITests(unittest.TestCase):
    """Testes de interface para a integração entre CalendarView, FlashcardsWidget e MainWindow."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_qapp()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._widgets: list = []
        self._stores: list[FlashcardStore] = []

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
        for s in self._stores:
            s.close()
        self.app.processEvents()
        self.app.processEvents()
        self._tmp.cleanup()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_calendar_view_displays_cell_badges_side_panel_and_emits_study_signal(self) -> None:
        settings = QSettings(str(self.root / "cal_fc.ini"), QSettings.Format.IniFormat)
        task_store = TaskStore(settings=settings)
        fc_store = FlashcardStore(self.root)
        self._stores.append(fc_store)

        now_local = datetime.now().astimezone()
        today_qdate = QDate.currentDate()
        today_iso = today_qdate.toString("yyyy-MM-dd")
        future_qdate = today_qdate.addDays(4)
        future_iso = future_qdate.toString("yyyy-MM-dd")
        empty_qdate = today_qdate.addDays(2)

        deck_redes = fc_store.create_deck("redes", now=now_local - timedelta(days=5))
        deck_so = fc_store.create_deck("sistemas", now=now_local - timedelta(days=5))

        # 2 cards em redes hoje (1 atrasado + 1 novo)
        c_over = fc_store.create_card(deck_redes.id, "Q1", "A1", now=now_local - timedelta(days=6))
        fc_store.review_card(c_over.id, Rating.EASY, now=now_local - timedelta(days=6))  # due -2d
        fc_store.create_card(deck_redes.id, "Q2", "A2", now=now_local)

        # 1 card em sistemas agendado para +4 dias
        c_fut = fc_store.create_card(deck_so.id, "Q3", "A3", now=now_local)
        fc_store.review_card(c_fut.id, Rating.EASY, now=now_local)

        cal = self._track(
            CalendarView(settings=settings, task_store=task_store, flashcard_store=fc_store)
        )
        cal.resize(920, 620)
        cal.apply_theme(theme.palette(theme.LIGHT))
        cal.add_task_for_date(today_iso, "Revisar slides")

        # Verifica reviews carregadas na data atual e futura
        today_reviews = cal.reviews_for_date(today_iso)
        self.assertEqual(len(today_reviews), 1)
        self.assertEqual(today_reviews[0].deck_name, "redes")
        self.assertEqual(today_reviews[0].count, 2)
        self.assertEqual(today_reviews[0].overdue_count, 1)

        future_reviews = cal.reviews_for_date(future_iso)
        self.assertEqual(len(future_reviews), 1)
        self.assertEqual(future_reviews[0].deck_name, "sistemas")
        self.assertEqual(future_reviews[0].count, 1)

        # Painel lateral em hoje lista o baralho e dispara studyDeckRequested ao clicar
        cal.select_date(today_qdate)
        self.assertEqual(cal.day_reviews_badge.text(), "(2)")
        self.assertEqual(cal.day_reviews_list.count(), 1)
        self.assertFalse(cal.empty_reviews_label.isVisibleTo(cal))

        row = cal.day_reviews_list.itemWidget(cal.day_reviews_list.item(0))
        self.assertIsInstance(row, _ReviewDeckRowWidget)
        self.assertEqual(row.label.text(), "redes")
        self.assertEqual(row.sub_label.text(), "2 cards due")

        requested: list[int] = []
        cal.studyDeckRequested.connect(requested.append)
        row.review_btn.click()
        self.assertEqual(requested, [deck_redes.id])

        # Dia sem revisões mostra estado vazio
        cal.select_date(empty_qdate)
        self.assertEqual(cal.day_reviews_badge.text(), "(0)")
        self.assertEqual(cal.day_reviews_list.count(), 0)
        self.assertTrue(cal.empty_reviews_label.isVisibleTo(cal))

        # Renderiza offscreen em claro e escuro sem erros
        cal.select_date(today_qdate)
        cal.grab()
        cal.apply_theme(theme.palette(theme.DARK))
        cal.grab()

    def test_main_window_quick_review_and_auto_refresh(self) -> None:
        workspace = self.root / "ws"
        workspace.mkdir()
        (workspace / "Nota.md").write_text("# Olá\n", encoding="utf-8")

        settings = QSettings(str(self.root / "mw_fc.ini"), QSettings.Format.IniFormat)
        win = self._track(MainWindow(settings=settings))
        win.resize(1100, 700)
        win.set_folder(workspace)
        self.app.processEvents()

        store = win.flashcards_view.store
        now_local = datetime.now().astimezone()
        today_iso = QDate.currentDate().toString("yyyy-MM-dd")
        future_iso = QDate.currentDate().addDays(4).toString("yyyy-MM-dd")

        deck = store.create_deck("redes", now=now_local)
        store.create_card(deck.id, "O que é HTTP?", "Protocolo web", now=now_local)

        # Alternar para a aba Calendário deve atualizar automaticamente as revisões
        win.set_active_tab(TAB_CALENDAR)
        self.assertEqual(win.active_tab, TAB_CALENDAR)
        self.assertEqual(len(win.calendar_view.reviews_for_date(today_iso)), 1)
        self.assertEqual(win.calendar_view.day_reviews_list.count(), 1)

        # Clicar no botão de ação rápida abre a aba Flashcards já estudando o baralho
        row = win.calendar_view.day_reviews_list.itemWidget(
            win.calendar_view.day_reviews_list.item(0)
        )
        self.assertIsInstance(row, _ReviewDeckRowWidget)
        row.review_btn.click()
        self.app.processEvents()

        self.assertEqual(win.active_tab, TAB_FLASHCARDS)
        self.assertTrue(win.flashcards_view.is_studying)
        self.assertEqual(win.flashcards_view.active_deck_id, deck.id)

        # Concluir a sessão de estudo (Rating.EASY -> +4 dias) deve atualizar o calendário automaticamente
        win.flashcards_view.reveal_answer()
        win.flashcards_view.rate_current_card(Rating.EASY, now=now_local)
        self.app.processEvents()

        self.assertEqual(win.calendar_view.reviews_for_date(today_iso), [])
        future_revs = win.calendar_view.reviews_for_date(future_iso)
        self.assertEqual(len(future_revs), 1)
        self.assertEqual(future_revs[0].deck_name, "redes")
        self.assertEqual(future_revs[0].count, 1)

    def test_unified_study_completion_updates_calendar_reviews(self) -> None:
        workspace = self.root / "ws_unified"
        workspace.mkdir()
        (workspace / "Nota.md").write_text("# Olá\n", encoding="utf-8")

        settings = QSettings(str(self.root / "mw_fc_unified.ini"), QSettings.Format.IniFormat)
        win = self._track(MainWindow(settings=settings))
        win.resize(1100, 700)
        win.set_folder(workspace)
        self.app.processEvents()

        store = win.flashcards_view.store
        now_local = datetime.now().astimezone()
        today_iso = QDate.currentDate().toString("yyyy-MM-dd")
        future_iso = QDate.currentDate().addDays(4).toString("yyyy-MM-dd")

        d_redes = store.create_deck("Redes", now=now_local)
        d_lei = store.create_deck("Lei 8112", now=now_local)
        store.create_card(d_redes.id, "O que é TCP?", "Protocolo orientado à conexão", now=now_local)
        store.create_card(d_lei.id, "Art. 1º?", "Regime jurídico", now=now_local)

        win.set_active_tab(TAB_CALENDAR)
        self.assertEqual(len(win.calendar_view.reviews_for_date(today_iso)), 2)

        win.set_active_tab(TAB_FLASHCARDS)
        self.assertEqual(win.flashcards_view.study_due_btn.text(), "Study due (2)")
        win.flashcards_view.study_due_btn.click()
        self.app.processEvents()

        self.assertTrue(win.flashcards_view.is_unified_study)
        while win.flashcards_view.current_card is not None:
            win.flashcards_view.reveal_answer()
            win.flashcards_view.rate_current_card(Rating.EASY, now=now_local)
            self.app.processEvents()

        # Ao encerrar a sessão unificada, o Calendário já reflete 0 pendentes hoje e 2 em +4 dias
        self.assertEqual(win.calendar_view.reviews_for_date(today_iso), [])
        future_revs = win.calendar_view.reviews_for_date(future_iso)
        self.assertEqual({r.deck_name for r in future_revs}, {"Redes", "Lei 8112"})
        self.assertEqual(sum(r.count for r in future_revs), 2)

    def test_editorial_month_heading_scale_and_no_clipping(self) -> None:
        from mdnotes import i18n

        prev_lang = i18n.get_language()
        settings = QSettings(str(self.root / "cal_typo.ini"), QSettings.Format.IniFormat)
        task_store = TaskStore(settings=settings)
        cal = self._track(CalendarView(settings=settings, task_store=task_store))
        cal.show()
        try:
            for pal_name in (theme.LIGHT, theme.DARK):
                p = theme.palette(pal_name)
                cal.setStyleSheet(theme.stylesheet(p))
                cal.apply_theme(p)

                month_px = cal.month_label.font().pixelSize()
                day_px = cal.day_title_label.font().pixelSize()
                self.assertGreaterEqual(month_px, 32)
                self.assertLessEqual(month_px, 36)
                self.assertGreater(month_px, day_px)
                self.assertEqual(cal.month_label.indent(), 0)
                self.assertEqual(
                    cal.month_label.mapTo(cal, cal.month_label.rect().topLeft()).x(),
                    cal.month_stats_badge.mapTo(cal, cal.month_stats_badge.rect().topLeft()).x(),
                )

                for lang, months in (
                    (i18n.LANG_EN, (9, 11, 12)),
                    (i18n.LANG_PT_BR, (2, 9, 12)),
                ):
                    i18n.set_language(lang)
                    cal.retranslate_ui()
                    for width, height in ((1280, 720), (1440, 900)):
                        cal.resize(width, height)
                        for month in months:
                            cal.select_date(QDate(2026, month, 15))
                            self.app.processEvents()
                            hint = cal.month_label.sizeHint()
                            self.assertGreaterEqual(cal.month_label.width(), hint.width())
                            self.assertGreaterEqual(cal.month_label.height(), hint.height())
                            # Garante que o rodapé continua integralmente visível
                            bar_bottom = cal.weekly_summary_bar.mapTo(
                                cal, cal.weekly_summary_bar.rect().bottomLeft()
                            ).y()
                            self.assertLessEqual(bar_bottom, cal.height())
        finally:
            i18n.set_language(prev_lang)


if __name__ == "__main__":
    unittest.main()

