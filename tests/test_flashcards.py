"""Testes unitários para Flashcards: algoritmo SM-2, persistência SQLite e interface."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from mdnotes.flashcards.scheduler import (
    DEFAULT_EASE_FACTOR,
    MIN_EASE_FACTOR,
    STATE_LEARNING,
    STATE_NEW,
    STATE_RELEARNING,
    STATE_REVIEW,
    Rating,
    ScheduleState,
    format_interval,
    preview_intervals,
    schedule_card,
)


class SchedulerSM2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)

    def test_new_card_learning_steps_and_graduation(self) -> None:
        new_card = ScheduleState(state=STATE_NEW, ease_factor=DEFAULT_EASE_FACTOR)

        # Preview inicial: Again=1 min, Hard=6 min, Good=10 min, Easy=4 dias
        previews = preview_intervals(new_card, now=self.now)
        self.assertEqual(previews[Rating.AGAIN], "1 min")
        self.assertEqual(previews[Rating.HARD], "6 min")
        self.assertEqual(previews[Rating.GOOD], "10 min")
        self.assertEqual(previews[Rating.EASY], "4 days")

        # Good -> avança para passo 1 (10 min)
        s1 = schedule_card(new_card, Rating.GOOD, now=self.now)
        self.assertEqual(s1.state, STATE_LEARNING)
        self.assertEqual(s1.step, 1)
        self.assertEqual(s1.due_at, self.now + timedelta(minutes=10))
        self.assertEqual(format_interval(s1.interval), "10 min")

        # Again no passo 1 volta ao passo 0 (1 min)
        s_again = schedule_card(s1, Rating.AGAIN, now=self.now)
        self.assertEqual(s_again.state, STATE_LEARNING)
        self.assertEqual(s_again.step, 0)
        self.assertEqual(s_again.due_at, self.now + timedelta(minutes=1))

        # Good no passo 1 gradua para revisão (1 dia)
        s_grad = schedule_card(s1, Rating.GOOD, now=self.now)
        self.assertEqual(s_grad.state, STATE_REVIEW)
        self.assertEqual(s_grad.repetitions, 1)
        self.assertEqual(s_grad.interval, 1.0)
        self.assertEqual(s_grad.due_at, self.now + timedelta(days=1))

    def test_new_card_easy_graduates_immediately(self) -> None:
        new_card = ScheduleState(state=STATE_NEW)
        s = schedule_card(new_card, Rating.EASY, now=self.now)
        self.assertEqual(s.state, STATE_REVIEW)
        self.assertEqual(s.repetitions, 1)
        self.assertEqual(s.interval, 4.0)
        self.assertGreater(s.ease_factor, DEFAULT_EASE_FACTOR)
        self.assertEqual(s.due_at, self.now + timedelta(days=4))

    def test_review_progression_lapses_and_ease_bounds(self) -> None:
        # 1ª revisão graduada (interval=1, reps=1) -> Good vai para 6 dias
        rev1 = ScheduleState(state=STATE_REVIEW, ease_factor=2.5, interval=1.0, repetitions=1)
        rev2 = schedule_card(rev1, Rating.GOOD, now=self.now)
        self.assertEqual(rev2.state, STATE_REVIEW)
        self.assertEqual(rev2.repetitions, 2)
        self.assertEqual(rev2.interval, 6.0)
        self.assertEqual(format_interval(rev2.interval, language="en"), "6 days")
        self.assertEqual(format_interval(rev2.interval, language="pt_BR"), "6 dias")

        # 2ª revisão -> Good multiplica por ease_factor (6 * 2.5 = 15 dias)
        rev3 = schedule_card(rev2, Rating.GOOD, now=self.now)
        self.assertEqual(rev3.repetitions, 3)
        self.assertEqual(rev3.interval, 15.0)

        # Hard reduz ease e aplica fator 1.2
        rev_hard = schedule_card(rev3, Rating.HARD, now=self.now)
        self.assertEqual(rev_hard.state, STATE_REVIEW)
        self.assertLess(rev_hard.ease_factor, rev3.ease_factor)
        self.assertEqual(rev_hard.interval, 18.0)

        # Easy aumenta ease e supera o intervalo de Good
        rev_easy = schedule_card(rev3, Rating.EASY, now=self.now)
        rev_good = schedule_card(rev3, Rating.GOOD, now=self.now)
        self.assertGreater(rev_easy.ease_factor, rev3.ease_factor)
        self.assertGreater(rev_easy.interval, rev_good.interval)

        # Again em revisão incrementa lapses, reduz ease e entra em relearning (10 min)
        lapsed = schedule_card(rev3, Rating.AGAIN, now=self.now)
        self.assertEqual(lapsed.state, STATE_RELEARNING)
        self.assertEqual(lapsed.lapses, 1)
        self.assertEqual(lapsed.repetitions, 0)
        self.assertAlmostEqual(lapsed.ease_factor, 2.3, places=3)
        self.assertEqual(lapsed.due_at, self.now + timedelta(minutes=10))

        # Relearning -> Good volta para review (1 dia)
        recovered = schedule_card(lapsed, Rating.GOOD, now=self.now)
        self.assertEqual(recovered.state, STATE_REVIEW)
        self.assertEqual(recovered.interval, 1.0)
        self.assertEqual(recovered.lapses, 1)

        # Ease nunca cai abaixo de MIN_EASE_FACTOR (1.3)
        low = ScheduleState(state=STATE_REVIEW, ease_factor=MIN_EASE_FACTOR, interval=5.0, repetitions=3)
        low_again = schedule_card(low, Rating.AGAIN, now=self.now)
        self.assertEqual(low_again.ease_factor, MIN_EASE_FACTOR)

    def test_format_interval_human_labels(self) -> None:
        self.assertEqual(format_interval(1 / 1440, language="en"), "1 min")
        self.assertEqual(format_interval(10 / 1440, language="en"), "10 min")
        self.assertEqual(format_interval(0.5, language="en"), "12 h")
        self.assertEqual(format_interval(1.0, language="en"), "1 day")
        self.assertEqual(format_interval(4.0, language="en"), "4 days")
        self.assertEqual(format_interval(60.0, language="en"), "2 months")
        self.assertEqual(format_interval(365.0, language="en"), "1 year")

        self.assertEqual(format_interval(1 / 1440, language="pt_BR"), "1 min")
        self.assertEqual(format_interval(10 / 1440, language="pt_BR"), "10 min")
        self.assertEqual(format_interval(0.5, language="pt_BR"), "12 h")
        self.assertEqual(format_interval(1.0, language="pt_BR"), "1 dia")
        self.assertEqual(format_interval(4.0, language="pt_BR"), "4 dias")
        self.assertEqual(format_interval(60.0, language="pt_BR"), "2 meses")
        self.assertEqual(format_interval(365.0, language="pt_BR"), "1 ano")


class FlashcardStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self._tmp = tempfile.TemporaryDirectory()
        self.ws1 = Path(self._tmp.name) / "ws_alpha"
        self.ws2 = Path(self._tmp.name) / "ws_beta"
        self.ws1.mkdir()
        self.ws2.mkdir()
        self.now = datetime(2026, 12, 7, 15, 0, 0, tzinfo=timezone.utc)
        from mdnotes.flashcards.store import FlashcardStore

        self.store = FlashcardStore(self.ws1)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_db_location_hidden_from_storage_and_crud(self) -> None:
        from mdnotes import storage
        from mdnotes.flashcards.store import FlashcardStoreError

        self.assertEqual(self.store.db_path, self.ws1.resolve() / ".tae-notes" / "flashcards.db")
        self.assertTrue(self.store.db_path.is_file())

        # Diretório .tae-notes não aparece na árvore de pastas/notas do storage
        self.assertEqual(storage.list_subfolders(self.ws1), [])
        self.assertEqual(storage.list_notes(self.ws1), [])

        deck = self.store.create_deck("Algoritmos", now=self.now)
        self.assertEqual(deck.name, "Algoritmos")
        self.assertEqual(deck.total_count, 0)

        with self.assertRaises(FlashcardStoreError):
            self.store.create_deck("Algoritmos")

        renamed = self.store.rename_deck(deck.id, "Estruturas de Dados", now=self.now)
        self.assertEqual(renamed.name, "Estruturas de Dados")

        c1 = self.store.create_card(
            deck.id, "Complexidade do Merge Sort?", "O(n log n)", "ordenacao, O(n)", now=self.now
        )
        c2 = self.store.create_card(
            deck.id, "O que é uma fila?", "Estrutura FIFO", "fila", now=self.now
        )
        self.assertEqual(c1.tags, "ordenacao, O(n)")

        c2_upd = self.store.update_card(c2.id, back="Estrutura FIFO (First In, First Out)", now=self.now)
        self.assertEqual(c2_upd.back, "Estrutura FIFO (First In, First Out)")

        decks = self.store.list_decks(now=self.now)
        self.assertEqual(len(decks), 1)
        self.assertEqual(decks[0].new_count, 2)
        self.assertEqual(decks[0].learning_count, 0)
        self.assertEqual(decks[0].review_count, 0)
        self.assertEqual(decks[0].total_count, 2)

        # Excluir card individual e depois excluir baralho (cascade)
        self.store.delete_card(c2.id)
        self.assertEqual(len(self.store.list_cards(deck.id)), 1)
        self.store.delete_deck(deck.id)
        self.assertEqual(self.store.list_decks(now=self.now), [])
        self.assertEqual(self.store.list_cards(), [])

    def test_review_updates_counts_due_queue_and_workspace_switch(self) -> None:
        deck = self.store.create_deck("Biologia", now=self.now)
        c1 = self.store.create_card(deck.id, "Mitocôndria", "Respiração celular", now=self.now)
        c2 = self.store.create_card(deck.id, "Ribossomo", "Síntese proteica", now=self.now)

        # Revisar c1 como Good (vai para learning, passo 1, 10 min) e c2 como Easy (review, 4 dias)
        r1 = self.store.review_card(c1.id, Rating.GOOD, now=self.now)
        r2 = self.store.review_card(c2.id, Rating.EASY, now=self.now)
        self.assertEqual(r1.state, STATE_LEARNING)
        self.assertEqual(r2.state, STATE_REVIEW)

        d_now = self.store.get_deck(deck.id, now=self.now)
        assert d_now is not None
        self.assertEqual(d_now.new_count, 0)
        self.assertEqual(d_now.learning_count, 1)
        self.assertEqual(d_now.review_count, 0)

        # Sem learn-ahead, c1 só vence em +10 min; com learn_ahead_minutes=15 já entra na fila
        self.assertEqual(self.store.get_due_cards(deck.id, now=self.now), [])
        ahead = self.store.get_due_cards(deck.id, now=self.now, learn_ahead_minutes=15)
        self.assertEqual([c.id for c in ahead], [c1.id])

        # Após 4 dias, c2 entra como revisão vencida
        later = self.now + timedelta(days=4, minutes=1)
        d_later = self.store.get_deck(deck.id, now=later)
        assert d_later is not None
        self.assertEqual(d_later.review_count, 1)
        due_later = self.store.get_due_cards(deck.id, now=later)
        self.assertEqual([c.id for c in due_later], [c1.id, c2.id])

        # Troca limpa de workspace isola totalmente os bancos
        self.store.set_workspace(self.ws2)
        self.assertEqual(self.store.list_decks(now=self.now), [])
        self.store.create_deck("História", now=self.now)
        self.assertEqual([d.name for d in self.store.list_decks(now=self.now)], ["História"])

        # Volta ao ws1 e verifica persistência intacta
        self.store.set_workspace(self.ws1)
        self.assertEqual([d.name for d in self.store.list_decks(now=self.now)], ["Biologia"])

    def test_list_cards_search_move_and_reset_progress(self) -> None:
        from mdnotes.flashcards.store import FlashcardStoreError

        d_bio = self.store.create_deck("Biologia", now=self.now)
        d_fis = self.store.create_deck("Física", now=self.now)

        c1 = self.store.create_card(
            d_bio.id, "O que é fotossíntese?", "Conversão de luz em energia química", "botânica, cloroplasto", now=self.now
        )
        c2 = self.store.create_card(
            d_fis.id, "Velocidade da luz?", "≈ 300.000 km/s no vácuo", "óptica, física", now=self.now
        )

        # list_cards retorna deck_name, due_date e status_label
        all_cards = self.store.list_cards()
        self.assertEqual([(c.id, c.deck_name, c.status_label) for c in all_cards], [
            (c1.id, "Biologia", "novo"),
            (c2.id, "Física", "novo"),
        ])
        self.assertEqual(all_cards[0].due_date, all_cards[0].due_at)

        # Busca case-insensitive com acentos em frente, verso e tags
        self.assertEqual([c.id for c in self.store.list_cards(search_query="FOTOSSÍNTESE")], [c1.id])
        self.assertEqual([c.id for c in self.store.list_cards(search_query="vácuo")], [c2.id])
        self.assertEqual([c.id for c in self.store.list_cards(search_query="BOTÂNICA")], [c1.id])
        self.assertEqual([c.id for c in self.store.list_cards(deck_id=d_fis.id, search_query="luz")], [c2.id])
        self.assertEqual(self.store.list_cards(deck_id=d_bio.id, search_query="vácuo"), [])

        # Mover card de baralho + editar conteúdo via update_card posicional
        moved = self.store.update_card(c2.id, d_bio.id, "Luz na fotossíntese?", "Fótons absorvidos pela clorofila", "botânica", now=self.now)
        self.assertEqual(moved.deck_id, d_bio.id)
        self.assertEqual(moved.deck_name, "Biologia")
        self.assertEqual(len(self.store.list_cards(deck_id=d_bio.id)), 2)
        self.assertEqual(len(self.store.list_cards(deck_id=d_fis.id)), 0)

        # Revisar card e depois resetar progresso para estado novo (ease 2.5, intervalo 0)
        reviewed = self.store.review_card(c1.id, Rating.EASY, now=self.now)
        self.assertEqual(reviewed.state, STATE_REVIEW)
        self.assertEqual(reviewed.status_label, "revisao")
        self.assertEqual(reviewed.interval, 4.0)
        self.assertGreater(reviewed.ease_factor, DEFAULT_EASE_FACTOR)

        later = self.now + timedelta(days=1)
        reset = self.store.reset_card_progress(c1.id, now=later)
        self.assertEqual(reset.state, STATE_NEW)
        self.assertEqual(reset.status_label, "novo")
        self.assertEqual(reset.step, 0)
        self.assertEqual(reset.ease_factor, DEFAULT_EASE_FACTOR)
        self.assertEqual(reset.interval, 0.0)
        self.assertEqual(reset.repetitions, 0)
        self.assertEqual(reset.lapses, 0)
        self.assertEqual(reset.due_date, later)

        with self.assertRaises(FlashcardStoreError):
            self.store.reset_card_progress(999999)

    def test_media_migration_storage_dedup_portability_and_cleanup(self) -> None:
        import hashlib
        import sqlite3
        from pathlib import Path

        from mdnotes.flashcards.store import FlashcardStore, FlashcardStoreError

        # 1. Migração segura em banco legado (sem colunas front_image/back_image)
        legacy_ws = Path(self._tmp.name) / "ws_legacy"
        legacy_meta = legacy_ws / ".tae-notes"
        legacy_meta.mkdir(parents=True)
        legacy_db = legacy_meta / "flashcards.db"
        conn = sqlite3.connect(str(legacy_db))
        conn.executescript(
            """
            CREATE TABLE decks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'new',
                step INTEGER NOT NULL DEFAULT 0,
                ease_factor REAL NOT NULL DEFAULT 2.5,
                interval REAL NOT NULL DEFAULT 0.0,
                repetitions INTEGER NOT NULL DEFAULT 0,
                lapses INTEGER NOT NULL DEFAULT 0,
                due_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO decks (id, name, created_at)
                VALUES (1, 'Legado', '2026-12-01T00:00:00.000000+00:00');
            INSERT INTO cards (
                deck_id, front, back, tags, due_at, created_at, updated_at
            ) VALUES (
                1, 'Pergunta antiga', 'Resposta antiga', '',
                '2026-12-01T00:00:00.000000+00:00',
                '2026-12-01T00:00:00.000000+00:00',
                '2026-12-01T00:00:00.000000+00:00'
            );
            """
        )
        conn.commit()
        conn.close()

        legacy_store = FlashcardStore(legacy_ws)
        try:
            legacy_cards = legacy_store.list_cards()
            self.assertEqual(len(legacy_cards), 1)
            self.assertEqual(legacy_cards[0].front, "Pergunta antiga")
            self.assertEqual(legacy_cards[0].front_image, "")
            self.assertEqual(legacy_cards[0].back_image, "")
        finally:
            legacy_store.close()

        # 2. Salvamento por arquivo (.png, .jpeg -> .jpg, .webp), SHA-256 e deduplicação
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload-1"
        jpg_bytes = b"\xff\xd8\xff" + b"fake-jpg-payload-2"
        webp_bytes = b"RIFF\x10\x00\x00\x00WEBP" + b"payload-3"

        src_png = Path(self._tmp.name) / "diagrama.png"
        src_png_copy = Path(self._tmp.name) / "copia.PNG"
        src_jpg = Path(self._tmp.name) / "foto.jpeg"
        src_webp = Path(self._tmp.name) / "grafico.webp"
        src_bad = Path(self._tmp.name) / "nota.txt"

        src_png.write_bytes(png_bytes)
        src_png_copy.write_bytes(png_bytes)
        src_jpg.write_bytes(jpg_bytes)
        src_webp.write_bytes(webp_bytes)
        src_bad.write_text("nao e imagem", encoding="utf-8")

        rel_png = self.store.save_media_image(src_png)
        rel_png_dup = self.store.save_media_image(src_png_copy)
        rel_jpg = self.store.save_media_image(src_jpg)
        rel_webp = self.store.save_media_image(src_webp)

        expected_png = f"media/{hashlib.sha256(png_bytes).hexdigest()[:16]}.png"
        expected_jpg = f"media/{hashlib.sha256(jpg_bytes).hexdigest()[:16]}.jpg"
        expected_webp = f"media/{hashlib.sha256(webp_bytes).hexdigest()[:16]}.webp"

        self.assertEqual(rel_png, expected_png)
        self.assertEqual(rel_png_dup, expected_png)
        self.assertEqual(rel_jpg, expected_jpg)
        self.assertEqual(rel_webp, expected_webp)
        self.assertNotIn("\\", rel_png)

        media_dir = self.ws1.resolve() / ".tae-notes" / "media"
        self.assertTrue((media_dir / Path(rel_png).name).is_file())
        self.assertTrue((media_dir / Path(rel_jpg).name).is_file())
        self.assertTrue((media_dir / Path(rel_webp).name).is_file())

        with self.assertRaises(FlashcardStoreError):
            self.store.save_media_image(src_bad)
        with self.assertRaises(FlashcardStoreError):
            self.store.save_media_image(Path(self._tmp.name) / "inexistente.png")

        # 3. Persistência no SQLite (incluindo card só com imagem) e bloqueio de path traversal
        deck = self.store.create_deck("Anatomia", now=self.now)
        with self.assertRaises(FlashcardStoreError):
            self.store.create_card(deck.id, "Q", "A", front_image="../fora.png", now=self.now)
        self.assertIsNone(self.store.resolve_media_path("../fora.png"))

        # Normaliza separador Windows '\' para POSIX '/' no banco
        c1 = self.store.create_card(
            deck.id,
            "",
            "Músculo deltoide",
            front_image=rel_png.replace("/", "\\"),
            back_image=rel_jpg,
            now=self.now,
        )
        c2 = self.store.create_card(
            deck.id,
            "Outro card com a mesma imagem",
            "",
            front_image=rel_png,
            back_image=rel_webp,
            now=self.now,
        )
        self.assertEqual(c1.front_image, rel_png)
        self.assertEqual(c1.back_image, rel_jpg)
        self.assertEqual(c2.back_image, rel_webp)

        # 4. Limpeza segura respeitando deduplicação (não remove arquivo ainda em uso por c2)
        self.store.delete_card(c1.id)
        self.assertTrue((media_dir / Path(rel_png).name).is_file())  # ainda usado por c2
        self.assertFalse((media_dir / Path(rel_jpg).name).is_file())  # órfão removido

        # Remover imagem do verso no update limpa o arquivo antigo
        c2_upd = self.store.update_card(c2.id, back="Verso em texto", back_image="", now=self.now)
        self.assertEqual(c2_upd.back_image, "")
        self.assertFalse((media_dir / Path(rel_webp).name).is_file())

        # Arquivo órfão solto em .tae-notes/media/ é removido por cleanup_unused_media()
        orphan_rel = self.store.save_media_image(b"\x89PNG\r\n\x1a\norphan-only")
        orphan_file = self.store.resolve_media_path(orphan_rel)
        assert orphan_file is not None
        self.assertTrue(orphan_file.is_file())
        self.assertEqual(self.store.cleanup_unused_media(), 1)
        self.assertFalse(orphan_file.is_file())
        self.assertTrue((media_dir / Path(rel_png).name).is_file())

        # Excluir baralho (cascade) remove também a mídia restante sem referências
        self.store.delete_deck(deck.id)
        self.assertFalse((media_dir / Path(rel_png).name).is_file())


class FlashcardsWidgetAndWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self._tmp = tempfile.TemporaryDirectory()
        self.ws1 = Path(self._tmp.name) / "estudos_1"
        self.ws2 = Path(self._tmp.name) / "estudos_2"
        self.ws1.mkdir()
        self.ws2.mkdir()
        self._widgets = []

    def tearDown(self) -> None:
        import gc

        for w in self._widgets:
            if hasattr(w, "flashcards_view"):
                w.flashcards_view.cleanup()
            if hasattr(w, "drawing_view"):
                w.drawing_view.cleanup()
            if hasattr(w, "cleanup"):
                w.cleanup()
            w.close()
            w.deleteLater()
        self._widgets.clear()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_widget_deck_table_study_shortcuts_and_theme(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        widget = self._track(FlashcardsWidget(workspace=self.ws1))
        widget.apply_theme(theme.palette(theme.LIGHT))
        self.assertEqual(widget.deck_table.rowCount(), 0)
        self.assertFalse(widget.empty_decks_label.isHidden())

        deck = widget.store.create_deck("Física")
        widget.store.create_card(deck.id, "Segunda lei de Newton?", "F = m * a", "mecânica")
        widget.store.create_card(deck.id, "Unidade de força no SI?", "Newton (N)", "unidades")
        widget.refresh()

        self.assertEqual(widget.deck_table.rowCount(), 1)
        self.assertEqual(widget.deck_table.item(0, 0).text(), "Física")
        self.assertEqual(widget.deck_table.item(0, 1).text(), "2")  # Novos
        self.assertEqual(widget.deck_table.item(0, 4).text(), "2")  # Total

        # Inicia sessão de estudo e valida fluxo com atalhos Espaço e 4 (Fácil)
        widget.start_study(deck.id)
        self.assertTrue(widget.is_studying)
        self.assertIsNotNone(widget.current_card)
        self.assertFalse(widget.is_answer_revealed)
        self.assertTrue(widget.back_label.isHidden())

        # Espaço revela a resposta e mostra os 4 botões com intervalos previstos
        space_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ")
        QApplication.sendEvent(widget, space_ev)
        self.assertTrue(widget.is_answer_revealed)
        self.assertFalse(widget.back_label.isHidden())
        self.assertIn("1 min", widget.rate_buttons[Rating.AGAIN].text())
        self.assertIn("10 min", widget.rate_buttons[Rating.GOOD].text())
        self.assertIn("4 days", widget.rate_buttons[Rating.EASY].text())

        # Tecla 4 avalia como Fácil (gradua por 4 dias) e avança para o 2º card
        key4_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_4, Qt.KeyboardModifier.NoModifier, "4")
        QApplication.sendEvent(widget, key4_ev)
        self.assertFalse(widget.is_answer_revealed)
        self.assertIsNotNone(widget.current_card)
        self.assertEqual(widget.current_card.front, "Unidade de força no SI?")

        # Revela e avalia o 2º card como Fácil -> sessão concluída
        widget.reveal_answer()
        widget.rate_current_card(Rating.EASY)
        self.assertIsNone(widget.current_card)
        self.assertFalse(widget.done_label.isHidden())

        # Tema escuro + Esc volta para baralhos
        widget.apply_theme(theme.palette(theme.DARK))
        esc_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, esc_ev)
        self.assertFalse(widget.is_studying)

    def test_main_window_flashcards_tab_and_hidden_metadata_dir(self) -> None:
        from unittest import mock

        from PySide6.QtCore import QSettings, Signal
        from PySide6.QtWidgets import QWidget

        from mdnotes import storage
        from mdnotes import window as window_mod

        class _StubEditor(QWidget):
            saveRequested = Signal(str, str)
            imagePasteRequested = Signal(str, str)
            noteLinkClicked = Signal(str)
            metaUpdated = Signal(int, list)
            exportPdfRequested = Signal()
            exportHtmlRequested = Signal()
            ready = Signal()

            def set_theme(self, _name: str, _bg: str) -> None:
                pass

            def setZoomFactor(self, _zoom: float) -> None:
                pass

            def set_base_dir(self, _folder) -> None:
                pass

            def load_document(self, *_args, **_kwargs) -> None:
                pass

            def show_empty(self, *_args, **_kwargs) -> None:
                pass

            def focus_editor(self) -> None:
                pass

            def flush(self, callback) -> None:
                callback(None)

        settings_ini = self.ws1.parent / "win_flashcards.ini"
        settings = QSettings(str(settings_ini), QSettings.Format.IniFormat)
        storage.create_note(self.ws1, "Resumo")

        with mock.patch.object(window_mod, "EditorView", _StubEditor):
            win = self._track(window_mod.MainWindow(settings=settings))
            win.set_folder(self.ws1)

            # .tae-notes/flashcards.db foi criado e NÃO aparece na árvore da Sidebar
            self.assertTrue((self.ws1 / ".tae-notes" / "flashcards.db").is_file())
            root_item = win.sidebar.tree.invisibleRootItem()
            names = [root_item.child(i).text(0) for i in range(root_item.childCount())]
            self.assertNotIn(".tae-notes", names)

            # Troca para a aba Flashcards (terceira aba)
            win.flashcards_tab_btn.click()
            self.assertEqual(win.active_tab, window_mod.TAB_FLASHCARDS)
            self.assertTrue(win.flashcards_tab_btn.isChecked())
            self.assertFalse(win.notes_tab_btn.isChecked())
            self.assertFalse(win.calendar_tab_btn.isChecked())
            self.assertIs(win.central_stack.currentWidget(), win.flashcards_view)

            win.flashcards_view.store.create_deck("Química")
            win.flashcards_view.refresh()
            self.assertEqual(win.flashcards_view.deck_table.rowCount(), 1)

            # Trocar de pasta raiz muda o banco de flashcards de forma limpa
            win.set_folder(self.ws2)
            self.assertEqual(win.flashcards_view.deck_table.rowCount(), 0)
            self.assertTrue((self.ws2 / ".tae-notes" / "flashcards.db").is_file())

    def test_browser_search_filter_edit_move_reset_delete(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        widget = self._track(FlashcardsWidget(workspace=self.ws1))
        widget.apply_theme(theme.palette(theme.LIGHT))

        d1 = widget.store.create_deck("História")
        d2 = widget.store.create_deck("Geografia")
        c1 = widget.store.create_card(d1.id, "Ano da Independência?\n(Brasil)", "1822\n7 de setembro", "brasil")
        c2 = widget.store.create_card(d2.id, "Capital do Japão?", "Tóquio", "ásia, capitais")
        widget.store.review_card(c1.id, Rating.EASY)
        widget.refresh()

        # Atalho B na tela de baralhos abre Gerenciar cards (Todos os baralhos)
        key_b = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.NoModifier, "b")
        QApplication.sendEvent(widget, key_b)
        self.assertTrue(widget.is_browsing)
        self.assertIsNone(widget.browser_page.selected_deck_id)
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 2)
        self.assertNotIn("\n", widget.browser_page.cards_table.item(0, 0).text())
        self.assertNotIn("\n", widget.browser_page.cards_table.item(0, 1).text())

        # Busca em tempo real (frente/verso/tags)
        widget.browser_page.search_input.setText("tóquio")
        widget.browser_page.flush_search()
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 1)
        self.assertEqual(widget.browser_page.cards_table.item(0, 0).text(), "Capital do Japão?")

        # Voltar aos baralhos e abrir filtrado por duplo clique na linha do baralho "História"
        widget.browser_page.back_btn.click()
        self.assertFalse(widget.is_browsing)
        hist_row = next(
            r for r in range(widget.deck_table.rowCount())
            if widget.deck_table.item(r, 0).text() == "História"
        )
        widget._on_deck_row_double_clicked(hist_row, 0)
        self.assertTrue(widget.is_browsing)
        self.assertEqual(widget.browser_page.selected_deck_id, d1.id)
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 1)

        # Resetar progresso via overlay de confirmação volta o card para Novo (ease 2.5, intervalo 0)
        widget.browser_page.reset_card(c1.id)
        self.assertTrue(widget.overlay.is_open)
        widget.overlay.confirm_ok_btn.click()
        self.assertFalse(widget.overlay.is_open)

        reset = widget.store.get_card(c1.id)
        assert reset is not None
        self.assertEqual(reset.state, STATE_NEW)
        self.assertEqual(reset.ease_factor, DEFAULT_EASE_FACTOR)
        self.assertEqual(reset.interval, 0.0)
        self.assertEqual(widget.browser_page.cards_table.item(0, 4).text(), "Novo")

        # Editar card no browser via overlay movendo-o para Geografia
        widget.browser_page.edit_card(c1.id)
        self.assertTrue(widget.overlay.is_open)
        geo_idx = widget.overlay.deck_combo.findData(d2.id)
        widget.overlay.deck_combo.setCurrentIndex(geo_idx)
        widget.overlay.front_edit.setPlainText("Capital histórica do Brasil?")
        widget.overlay.back_edit.setPlainText("Salvador / Rio / Brasília")
        widget.overlay.tags_edit.setText("brasil, capitais")
        widget.overlay.card_save_btn.click()
        self.assertFalse(widget.overlay.is_open)

        updated = widget.store.get_card(c1.id)
        assert updated is not None
        self.assertEqual(updated.deck_id, d2.id)
        # Como o filtro está em História, agora fica vazio; mudando para Todos volta com 2 cards em Geografia
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 0)
        widget.browser_page.open_for_deck(None)
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 2)
        self.assertEqual(len(widget.store.list_cards(deck_id=d2.id)), 2)

        # Excluir card com confirmação in-window
        widget.browser_page.delete_card(c2.id)
        self.assertTrue(widget.overlay.is_open)
        widget.overlay.confirm_ok_btn.click()
        self.assertFalse(widget.overlay.is_open)
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 1)
        self.assertIsNone(widget.store.get_card(c2.id))

    def test_study_quick_edit_shortcut_updates_card_live(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from mdnotes.flashcards import FlashcardsWidget

        widget = self._track(FlashcardsWidget(workspace=self.ws1))
        d1 = widget.store.create_deck("Matemática")
        d2 = widget.store.create_deck("Cálculo")
        c1 = widget.store.create_card(d1.id, "Derivada de x²?", "2x", "básico")
        widget.store.create_card(d1.id, "Integral de 2x?", "x² + C", "básico")

        widget.start_study(d1.id)
        self.assertEqual(widget.current_card.id, c1.id)
        widget.reveal_answer()

        # Atalho E abre overlay de edição rápida e Ctrl+Enter salva atualizando o card na hora
        key_e = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_E, Qt.KeyboardModifier.NoModifier, "e")
        QApplication.sendEvent(widget, key_e)
        self.assertTrue(widget.overlay.is_open)

        widget.overlay.front_edit.setPlainText("Derivada de x² em relação a x?")
        widget.overlay.back_edit.setPlainText("2x (regra da potência)")
        widget.overlay.tags_edit.setText("derivadas")

        ctrl_enter = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ControlModifier,
        )
        QApplication.sendEvent(widget.overlay.front_edit, ctrl_enter)
        self.assertFalse(widget.overlay.is_open)

        self.assertEqual(widget.front_label.text(), "Derivada de x² em relação a x?")
        self.assertEqual(widget.back_label.text(), "2x (regra da potência)")
        self.assertEqual(widget.card_tags_label.text(), "derivadas")
        self.assertTrue(widget.is_answer_revealed)

        # Mover o card para outro baralho durante o estudo avança automaticamente para o próximo card
        widget.edit_card_btn.click()
        self.assertTrue(widget.overlay.is_open)
        calc_idx = widget.overlay.deck_combo.findData(d2.id)
        widget.overlay.deck_combo.setCurrentIndex(calc_idx)
        widget.overlay.card_save_btn.click()
        self.assertFalse(widget.overlay.is_open)

        self.assertIsNotNone(widget.current_card)
        self.assertEqual(widget.current_card.front, "Integral de 2x?")

    def test_in_window_overlay_esc_backdrop_resize_and_zero_qdialogs(self) -> None:
        import ast
        from pathlib import Path

        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QKeyEvent, QMouseEvent
        from PySide6.QtWidgets import QApplication, QDialog, QMainWindow

        from mdnotes.flashcards import FlashcardsWidget

        # 1. Auditoria estática: zero QDialog / QInputDialog / QMessageBox em mdnotes/flashcards/
        fc_dir = Path(__file__).resolve().parent.parent / "mdnotes" / "flashcards"
        forbidden = {"QDialog", "QInputDialog", "QMessageBox"}
        for py_file in sorted(fc_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        self.assertNotIn(alias.name, forbidden, f"{py_file.name} importa {alias.name}")

        # 2. Overlay é filho da MainWindow (nunca janela QDialog separada) e acompanha resize
        host = self._track(QMainWindow())
        host.resize(960, 640)
        fc = FlashcardsWidget(workspace=self.ws1, parent=host)
        host.setCentralWidget(fc)
        host.show()
        self._app.processEvents()

        # Cria baralho via ação do menu "···" -> overlay de texto
        fc.new_deck_action.trigger()
        self._app.processEvents()
        self.assertTrue(fc.overlay.is_open)
        self.assertIs(fc.overlay.parentWidget(), host)
        self.assertEqual(fc.overlay.geometry(), host.rect())
        self.assertEqual(fc.overlay.panel.width(), 420)
        self.assertLess(fc.overlay.panel.height(), 260)
        self.assertFalse(isinstance(fc.overlay, QDialog))
        self.assertEqual(
            [w for w in QApplication.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()],
            [],
        )

        fc.overlay.text_input.setText("Wayland")
        fc.overlay.text_save_btn.click()
        self.assertFalse(fc.overlay.is_open)
        self.assertEqual([d.name for d in fc.store.list_decks()], ["Wayland"])

        # Abre editor de card in-window (amplo 2 colunas) e valida redimensionamento da janela host
        fc.new_card_btn.click()
        self._app.processEvents()
        self.assertTrue(fc.overlay.is_open)
        self.assertGreaterEqual(fc.overlay.panel.width(), 780)
        self.assertLessEqual(fc.overlay.panel.width(), 1120)
        self.assertGreater(fc.overlay.panel.height(), 420)
        host.resize(1120, 720)
        self._app.processEvents()
        self.assertEqual(fc.overlay.geometry(), host.rect())

        # Validação inline impede salvar frente vazia sem fechar o modal
        fc.overlay.card_save_btn.click()
        self.assertTrue(fc.overlay.is_open)
        self.assertFalse(fc.overlay.card_error_label.isHidden())

        # Clicar dentro do painel central NÃO fecha o overlay
        inside_pt = fc.overlay.panel.geometry().center()
        inside_ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(inside_pt),
            QPointF(fc.overlay.mapToGlobal(inside_pt)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(fc.overlay, inside_ev)
        self.assertTrue(fc.overlay.is_open)

        # Clicar no backdrop fora do painel central fecha/cancela com segurança
        backdrop_pt = QPoint(6, 6)
        self.assertFalse(fc.overlay.panel.geometry().contains(backdrop_pt))
        outside_ev = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(backdrop_pt),
            QPointF(fc.overlay.mapToGlobal(backdrop_pt)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(fc.overlay, outside_ev)
        self.assertFalse(fc.overlay.is_open)

        # Reabre e fecha via Esc mesmo com foco no campo de texto
        fc.new_card_btn.click()
        self._app.processEvents()
        self.assertTrue(fc.overlay.is_open)
        esc_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(fc.overlay.front_edit, esc_ev)
        self.assertFalse(fc.overlay.is_open)

        # Reabre, preenche e salva via Ctrl+Enter
        fc.new_card_btn.click()
        self._app.processEvents()
        fc.overlay.front_edit.setPlainText("Qual protocolo substitui X11?")
        fc.overlay.back_edit.setPlainText("Wayland")
        ctrl_ret = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier
        )
        QApplication.sendEvent(fc.overlay.back_edit, ctrl_ret)
        self.assertFalse(fc.overlay.is_open)
        self.assertEqual(len(fc.store.list_cards()), 1)

        fc.cleanup()

    def test_card_images_attach_paste_study_render_browser_and_cleanup(self) -> None:
        from pathlib import Path
        from unittest import mock

        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QColor, QImage, QKeyEvent
        from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget
        from mdnotes.flashcards.store import FlashcardStoreError

        # Gera duas imagens reais distintas (PNG em disco e QImage no clipboard)
        front_img = QImage(320, 180, QImage.Format.Format_ARGB32)
        front_img.fill(QColor("#3f6f9f"))
        front_src = Path(self._tmp.name) / "estrutura.png"
        self.assertTrue(front_img.save(str(front_src), "PNG"))

        back_img = QImage(240, 140, QImage.Format.Format_ARGB32)
        back_img.fill(QColor("#3f846b"))

        host = self._track(QMainWindow())
        host.resize(980, 680)
        widget = FlashcardsWidget(workspace=self.ws1, parent=host)
        host.setCentralWidget(widget)
        widget.apply_theme(theme.palette(theme.LIGHT))
        host.show()
        self._app.processEvents()

        # Valida rejeição de QImage nulo diretamente no store
        with self.assertRaises(FlashcardStoreError):
            widget.store.save_media_image(QImage())

        deck = widget.store.create_deck("Circuitos")
        widget.refresh()

        media_dir = self.ws1.resolve() / ".tae-notes" / "media"

        # 1. Colar imagem e cancelar o overlay NÃO deve deixar arquivos órfãos em .tae-notes/media/
        widget.prompt_new_card(deck_id=deck.id)
        self._app.processEvents()
        QApplication.clipboard().setImage(back_img)
        ctrl_v = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier,
        )
        QApplication.sendEvent(widget.overlay.front_edit, ctrl_v)
        self.assertFalse(widget.overlay.front_image_bar.isHidden())
        widget.overlay.dismiss()
        self.assertFalse(media_dir.exists() and any(media_dir.iterdir()))

        # 2. Novo card: anexa PNG na frente via seletor de arquivo e cola QImage no verso via Ctrl+V
        widget.prompt_new_card(deck_id=deck.id)
        self._app.processEvents()
        widget.overlay.front_edit.setPlainText("Identifique o bloco do circuito:")
        widget.overlay.back_edit.setPlainText("Amplificador inversor")

        with mock.patch.object(
            QFileDialog, "getOpenFileName", return_value=(str(front_src), "Imagens (*.png *.jpg *.jpeg *.webp)")
        ):
            self.assertTrue(widget.overlay.choose_image_file("front"))
        self.assertFalse(widget.overlay.front_image_bar.isHidden())

        QApplication.clipboard().setImage(back_img)
        ctrl_v_back = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier,
        )
        QApplication.sendEvent(widget.overlay.back_edit, ctrl_v_back)
        self.assertFalse(widget.overlay.back_image_bar.isHidden())

        self.assertTrue(widget.overlay.submit_card())
        self.assertFalse(widget.overlay.is_open)

        cards = widget.store.list_cards(deck.id)
        self.assertEqual(len(cards), 1)
        saved = cards[0]
        self.assertTrue(saved.front_image.startswith("media/"))
        self.assertTrue(saved.front_image.endswith(".png"))
        self.assertTrue(saved.back_image.startswith("media/"))
        self.assertTrue(saved.back_image.endswith(".png"))
        self.assertNotEqual(saved.front_image, saved.back_image)

        front_file = widget.store.resolve_media_path(saved.front_image)
        back_file = widget.store.resolve_media_path(saved.back_image)
        assert front_file is not None and back_file is not None
        self.assertTrue(front_file.is_file())
        self.assertTrue(back_file.is_file())

        # 3. Revisão: frente mostra imagem imediatamente; verso só mostra após revelar resposta
        widget.start_study(deck.id)
        self._app.processEvents()
        self.assertFalse(widget.front_image_label.isHidden())
        self.assertTrue(widget.front_image_label.has_image())
        self.assertTrue(widget.back_image_label.isHidden())

        widget.reveal_answer()
        self._app.processEvents()
        self.assertFalse(widget.back_image_label.isHidden())
        self.assertTrue(widget.back_image_label.has_image())

        # Renderização nos temas claro e escuro com imagens visíveis
        host.grab()
        widget.apply_theme(theme.palette(theme.DARK))
        host.grab()

        # 4. Edição rápida (E): pré-visualizações carregam; remover imagem do verso limpa o arquivo
        widget.prompt_edit_current_card()
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_open)
        self.assertFalse(widget.overlay.front_image_bar.isHidden())
        self.assertFalse(widget.overlay.back_image_bar.isHidden())

        widget.overlay.back_remove_image_btn.click()
        self.assertTrue(widget.overlay.back_image_bar.isHidden())
        self.assertTrue(widget.overlay.submit_card())
        self._app.processEvents()

        self.assertFalse(widget.front_image_label.isHidden())
        self.assertTrue(widget.back_image_label.isHidden())
        self.assertTrue(front_file.is_file())
        self.assertFalse(back_file.is_file())

        # 5. Card somente com imagem (sem texto) exibe [Imagem] e ícone no gerenciador
        img_only_rel = widget.store.save_media_image(back_img)
        c_img_only = widget.store.create_card(
            deck.id, "", "", front_image=img_only_rel, back_image=img_only_rel
        )
        widget.show_browser(deck.id)
        self._app.processEvents()
        self.assertEqual(widget.browser_page.cards_table.rowCount(), 2)
        self.assertFalse(widget.browser_page.cards_table.item(0, 0).icon().isNull())
        self.assertEqual(widget.browser_page.cards_table.item(1, 0).text(), "[Imagem]")
        self.assertEqual(widget.browser_page.cards_table.item(1, 1).text(), "[Imagem]")
        self.assertFalse(widget.browser_page.cards_table.item(1, 0).icon().isNull())

        # Limpeza ao concluir estudo (esconde rótulos de imagem) e ao excluir card só-imagem
        widget.browser_page.delete_card(c_img_only.id, confirm=False)
        img_only_file = widget.store.resolve_media_path(img_only_rel)
        assert img_only_file is not None
        self.assertFalse(img_only_file.is_file())

        widget.start_study(deck.id)
        widget.reveal_answer()
        widget.rate_current_card(Rating.EASY)
        self.assertTrue(widget.front_image_label.isHidden())
        self.assertTrue(widget.back_image_label.isHidden())

        widget.cleanup()

    def test_confirm_modal_compact_height_pluralization_and_subtle_danger_style(self) -> None:
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QMainWindow

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        host = self._track(QMainWindow())
        host.resize(1100, 720)
        widget = FlashcardsWidget(workspace=self.ws1, parent=host)
        host.setCentralWidget(widget)
        widget.apply_theme(theme.palette(theme.LIGHT))
        host.show()
        self._app.processEvents()

        # 1. Baralho vazio -> "sem cards" e altura compacta
        deck = widget.store.create_deck("Algoritmos")
        widget.refresh()

        widget.confirm_delete_deck(deck.id)
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_open)
        self.assertIn("no cards", widget.overlay.confirm_message_label.text())
        self.assertEqual(widget.overlay.panel.width(), 420)
        self.assertLess(widget.overlay.panel.height(), 220)
        self.assertEqual(widget.overlay.confirm_ok_btn.objectName(), "FlashcardsDangerBtn")

        # Verifica que não há espaço vazio gigante entre o título e a mensagem
        title_bottom = widget.overlay.title_label.geometry().bottom()
        msg_top = widget.overlay.pages.geometry().top() + widget.overlay.confirm_message_label.geometry().top()
        self.assertLessEqual(msg_top - title_bottom, 24)
        widget.overlay.dismiss()

        # 2. Abre editor de card alto (com imagens anexadas), fecha e reabre confirmação -> continua compacto
        img = QImage(200, 120, QImage.Format.Format_ARGB32)
        img.fill(QColor("#3f6f9f"))
        widget.prompt_new_card(deck_id=deck.id)
        self._app.processEvents()
        widget.overlay.set_side_image("front", img)
        widget.overlay.set_side_image("back", img)
        self._app.processEvents()
        card_panel_h = widget.overlay.panel.height()
        self.assertGreater(card_panel_h, 420)
        widget.overlay.dismiss()

        # 1 card -> pluralização singular "1 card"
        widget.store.create_card(deck.id, "Q1", "A1")
        widget.refresh()
        widget.confirm_delete_deck(deck.id)
        self._app.processEvents()
        self.assertIn("1 card?", widget.overlay.confirm_message_label.text())
        self.assertNotIn("card(s)", widget.overlay.confirm_message_label.text())
        self.assertLess(widget.overlay.panel.height(), 220)
        self.assertLess(widget.overlay.panel.height(), card_panel_h - 150)
        widget.overlay.dismiss()

        # 2 cards -> pluralização plural "2 cards"
        widget.store.create_card(deck.id, "Q2", "A2")
        widget.refresh()
        widget.confirm_delete_deck(deck.id)
        self._app.processEvents()
        self.assertIn("2 cards?", widget.overlay.confirm_message_label.text())
        self.assertLess(widget.overlay.panel.height(), 220)

        # Renderização nos temas claro e escuro sem preenchimento vermelho saturado
        for mode in (theme.LIGHT, theme.DARK):
            pal = theme.palette(mode)
            qss = theme.stylesheet(pal)
            self.assertIn("QPushButton#FlashcardsDangerBtn", qss)
            self.assertNotIn(f"QPushButton#FlashcardsDangerBtn {{\n    background-color: {pal.danger};", qss)
            widget.apply_theme(pal)
            host.grab()

        widget.overlay.dismiss()
        widget.cleanup()

    def test_card_formatting_shortcuts_study_cloze_and_browser_preview(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent, QTextCursor
        from PySide6.QtWidgets import QApplication, QMainWindow

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        host = self._track(QMainWindow())
        host.resize(1000, 680)
        widget = FlashcardsWidget(workspace=self.ws1, parent=host)
        host.setCentralWidget(widget)
        widget.apply_theme(theme.palette(theme.LIGHT))
        host.show()
        self._app.processEvents()

        deck = widget.store.create_deck("Biologia")
        widget.refresh()

        # 1. Testa atalhos Ctrl+B (aplicar e remover), Ctrl+Shift+C (cloze) e botão código multilinha
        widget.prompt_new_card(deck_id=deck.id)
        self._app.processEvents()

        widget.overlay.front_edit.setPlainText("A mitocôndria produz ATP.")
        cursor = widget.overlay.front_edit.textCursor()
        cursor.setPosition(21)
        cursor.setPosition(24, QTextCursor.MoveMode.KeepAnchor)  # "ATP"
        widget.overlay.front_edit.setTextCursor(cursor)

        ctrl_b = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QApplication.sendEvent(widget.overlay.front_edit, ctrl_b)
        self.assertEqual(widget.overlay.front_edit.toPlainText(), "A mitocôndria produz **ATP**.")

        # Selecionar o trecho já formatado e pressionar Ctrl+B novamente remove os marcadores
        cursor = widget.overlay.front_edit.textCursor()
        cursor.setPosition(21)
        cursor.setPosition(28, QTextCursor.MoveMode.KeepAnchor)  # "**ATP**"
        widget.overlay.front_edit.setTextCursor(cursor)
        QApplication.sendEvent(widget.overlay.front_edit, ctrl_b)
        self.assertEqual(widget.overlay.front_edit.toPlainText(), "A mitocôndria produz ATP.")

        # Aplica Cloze via Ctrl+Shift+C em "mitocôndria" e negrito via botão em "ATP"
        cursor = widget.overlay.front_edit.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(13, QTextCursor.MoveMode.KeepAnchor)  # "mitocôndria"
        widget.overlay.front_edit.setTextCursor(cursor)
        ctrl_shift_c = QKeyEvent(
            QEvent.Type.KeyPress,
            Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        QApplication.sendEvent(widget.overlay.front_edit, ctrl_shift_c)
        self.assertEqual(
            widget.overlay.front_edit.toPlainText(),
            "A {{c1::mitocôndria}} produz ATP.",
        )

        # Define frente com dica no cloze e verso com código, destaque e lista
        widget.overlay.front_edit.setPlainText("A {{c1::mitocôndria::organela}} produz **ATP**.")
        widget.overlay.back_edit.setPlainText(
            "Função ==principal==:\n- Respiração celular\n- `C6H12O6 + O2`\n```\nATP >= 30\n```"
        )
        self.assertTrue(widget.overlay.submit_card())

        # 2. Revisão: antes de revelar, cloze mostra [organela] e oculta "mitocôndria"
        widget.start_study(deck.id)
        self._app.processEvents()
        self.assertEqual(widget.front_label.textFormat(), Qt.TextFormat.RichText)
        self.assertIn("[organela]", widget.front_label.text())
        self.assertNotIn("mitocôndria", widget.front_label.text())
        self.assertIn("<b>ATP</b>", widget.front_label.text())

        # Após revelar, cloze exibe "mitocôndria" e verso renderiza lista, código e bloco <pre> escapado
        widget.reveal_answer()
        self._app.processEvents()
        self.assertIn("mitocôndria", widget.front_label.text())
        self.assertNotIn("[organela]", widget.front_label.text())
        self.assertEqual(widget.back_label.textFormat(), Qt.TextFormat.RichText)
        self.assertIn("<ul", widget.back_label.text())
        self.assertIn("<code", widget.back_label.text())
        self.assertIn("<pre", widget.back_label.text())
        self.assertIn("ATP &gt;= 30", widget.back_label.text())

        # Tema escuro re-renderiza sem erros
        widget.apply_theme(theme.palette(theme.DARK))
        host.grab()

        # 3. Gerenciador mostra resumo limpo sem sintaxe bruta ({{c1:: / ** / ==)
        widget.show_browser(deck.id)
        self._app.processEvents()
        self.assertEqual(
            widget.browser_page.cards_table.item(0, 0).text(),
            "A mitocôndria produz ATP.",
        )
        self.assertNotIn("==", widget.browser_page.cards_table.item(0, 1).text())
        self.assertNotIn("```", widget.browser_page.cards_table.item(0, 1).text())

        widget.cleanup()

    def test_card_editor_preview_toggle_ctrl_p_height_and_footer(self) -> None:
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent
        from PySide6.QtWidgets import QApplication, QMainWindow

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        host = self._track(QMainWindow())
        host.resize(1024, 700)
        widget = FlashcardsWidget(workspace=self.ws1, parent=host)
        host.setCentralWidget(widget)
        widget.apply_theme(theme.palette(theme.LIGHT))
        host.show()
        self._app.processEvents()

        deck = widget.store.create_deck("Programação")
        widget.refresh()

        # Seletor Editar|Preview fica oculto em modais de confirmação/texto
        widget.confirm_delete_deck(deck.id)
        self._app.processEvents()
        self.assertTrue(widget.overlay.card_mode_toggle_frame.isHidden())
        widget.overlay.dismiss()

        # Abre editor de card -> seletor visível, modo Editar ativo e rodapé encurtado
        widget.prompt_new_card(deck_id=deck.id)
        self._app.processEvents()
        self.assertFalse(widget.overlay.card_mode_toggle_frame.isHidden())
        self.assertFalse(widget.overlay.is_card_preview_mode)
        self.assertTrue(widget.overlay.edit_mode_btn.isChecked())
        self.assertFalse(widget.overlay.preview_mode_btn.isChecked())
        self.assertEqual(
            widget.overlay.card_hint_label.text(),
            "Ctrl+Enter Save · Ctrl+V Image · Esc Close",
        )

        # Preenche com Markdown, cloze e imagem anexada
        widget.overlay.front_edit.setPlainText(
            "**Complexidade** *média* de `dict` em {{c1::Python}}?"
        )
        widget.overlay.back_edit.setPlainText("==O(1)== via *tabela hash* (`hash()`).")
        sample_img = QImage(220, 120, QImage.Format.Format_ARGB32)
        sample_img.fill(QColor("#3f6f9f"))
        widget.overlay.set_side_image("front", sample_img)
        self._app.processEvents()

        edit_panel_h = widget.overlay.panel.height()
        host_size_before = host.size()

        # Alterna para Preview via Ctrl+P -> renderiza HTML + cloze [...] + imagem sem mudar altura
        ctrl_p = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier
        )
        QApplication.sendEvent(widget.overlay.front_edit, ctrl_p)
        self._app.processEvents()

        self.assertTrue(widget.overlay.is_card_preview_mode)
        self.assertTrue(widget.overlay.preview_mode_btn.isChecked())
        self.assertFalse(widget.overlay.edit_mode_btn.isChecked())
        self.assertIs(
            widget.overlay.card_body_stack.currentWidget(),
            widget.overlay.card_preview_body,
        )
        self.assertEqual(widget.overlay.panel.height(), edit_panel_h)
        self.assertEqual(host.size(), host_size_before)

        self.assertEqual(widget.overlay.preview_front_label.textFormat(), Qt.TextFormat.RichText)
        self.assertIn("<b>Complexidade</b>", widget.overlay.preview_front_label.text())
        self.assertIn("<i>média</i>", widget.overlay.preview_front_label.text())
        self.assertIn("<code", widget.overlay.preview_front_label.text())
        self.assertIn("[…]", widget.overlay.preview_front_label.text())
        self.assertNotIn("Python", widget.overlay.preview_front_label.text())
        self.assertFalse(widget.overlay.preview_front_image.isHidden())
        self.assertFalse(widget.overlay.preview_front_image.pixmap().isNull())

        self.assertEqual(widget.overlay.preview_back_label.textFormat(), Qt.TextFormat.RichText)
        self.assertIn("O(1)", widget.overlay.preview_back_label.text())
        self.assertIn("<i>tabela hash</i>", widget.overlay.preview_back_label.text())
        self.assertIn("<code", widget.overlay.preview_back_label.text())

        # Renderização do Preview em ambos os temas
        host.grab()
        widget.apply_theme(theme.palette(theme.DARK))
        host.grab()

        # Clicar no preview do verso volta para Editar com foco no campo de texto
        click_pt = QPointF(widget.overlay.preview_back_label.rect().center())
        click_ev = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            click_pt,
            QPointF(widget.overlay.preview_back_label.mapToGlobal(click_pt.toPoint())),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget.overlay.preview_back_label, click_ev)
        self._app.processEvents()
        self.assertFalse(widget.overlay.is_card_preview_mode)
        self.assertIs(
            widget.overlay.card_body_stack.currentWidget(),
            widget.overlay.card_edit_body,
        )
        self.assertIs(QApplication.focusWidget(), widget.overlay.back_edit)

        # Volta ao Preview pelo botão e salva via Ctrl+Enter
        widget.overlay.preview_mode_btn.click()
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_card_preview_mode)
        ctrl_enter = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier
        )
        QApplication.sendEvent(widget.overlay, ctrl_enter)
        self.assertFalse(widget.overlay.is_open)
        self.assertEqual(len(widget.store.list_cards(deck.id)), 1)

        widget.cleanup()

    def test_browser_search_debounce_and_arrow_navigation(self) -> None:
        from unittest import mock

        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from mdnotes.flashcards import FlashcardsWidget

        widget = FlashcardsWidget(workspace=self.ws1)
        try:
            widget.show()
            self._app.processEvents()

            d1 = widget.store.create_deck("Biologia")
            d2 = widget.store.create_deck("Química")
            widget.store.create_card(d1.id, "Mitocôndria", "Respiração celular")
            widget.store.create_card(d1.id, "Ribossomo", "Síntese proteica")
            widget.store.create_card(d2.id, "Água", "H2O")
            widget.refresh()

            # Navegação por setas Up/Down na tabela de baralhos
            down_ev = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier
            )
            up_ev = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier
            )
            QApplication.sendEvent(widget, down_ev)
            self.assertEqual(widget.deck_table.currentRow(), 0)
            QApplication.sendEvent(widget, down_ev)
            self.assertEqual(widget.deck_table.currentRow(), 1)
            QApplication.sendEvent(widget, up_ev)
            self.assertEqual(widget.deck_table.currentRow(), 0)

            # Abre o navegador de cards e testa debounce na busca
            widget.show_browser()
            self.assertEqual(widget.browser_page.cards_table.rowCount(), 3)

            with mock.patch.object(
                widget.store, "list_cards", wraps=widget.store.list_cards
            ) as list_spy:
                widget.browser_page.search_input.setText("m")
                widget.browser_page.search_input.setText("mito")
                self.assertTrue(widget.browser_page._search_timer.isActive())
                self.assertEqual(list_spy.call_count, 0)

                widget.browser_page.flush_search()
                self.assertEqual(list_spy.call_count, 1)
                self.assertEqual(widget.browser_page.cards_table.rowCount(), 1)

            # Limpar busca recarrega imediatamente todos os cards
            widget.browser_page.search_input.setText("")
            self.assertFalse(widget.browser_page._search_timer.isActive())
            self.assertEqual(widget.browser_page.cards_table.rowCount(), 3)

            # Navegação por setas Up/Down na tabela de cards
            QApplication.sendEvent(widget.browser_page, down_ev)
            self.assertEqual(widget.browser_page.cards_table.currentRow(), 0)
            QApplication.sendEvent(widget.browser_page, down_ev)
            self.assertEqual(widget.browser_page.cards_table.currentRow(), 1)
            QApplication.sendEvent(widget.browser_page, up_ev)
            self.assertEqual(widget.browser_page.cards_table.currentRow(), 0)
        finally:
            widget.cleanup()
            widget.close()
            widget.deleteLater()
            self._app.processEvents()

    def test_modal_overlay_focus_trap_cycles_internally(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from mdnotes.flashcards import FlashcardsWidget

        widget = FlashcardsWidget(workspace=self.ws1)
        try:
            widget.resize(900, 640)
            widget.show()
            self._app.processEvents()

            widget.overlay.open_text_prompt(
                "Novo baralho",
                "Nome:",
                on_submit=lambda _v: None,
            )
            self._app.processEvents()
            self.assertTrue(widget.overlay.is_open)

            focusables = widget.overlay._focusable_modal_widgets()
            self.assertGreaterEqual(len(focusables), 3)

            # Tab repetido deve circular apenas dentro do modal (nunca escapar para fora)
            visited = []
            for _ in range(len(focusables) + 2):
                tab_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier
                )
                current = QApplication.focusWidget() or widget.overlay.text_input
                QApplication.sendEvent(current, tab_ev)
                self._app.processEvents()
                focused = QApplication.focusWidget()
                self.assertIn(focused, focusables)
                visited.append(focused)

            # Deve ter dado a volta completa (wrap-around)
            self.assertGreaterEqual(len(set(visited)), len(focusables))

            # Shift+Tab (Backtab) também permanece preso no modal
            back_ev = QKeyEvent(
                QEvent.Type.KeyPress,
                Qt.Key.Key_Backtab,
                Qt.KeyboardModifier.ShiftModifier,
            )
            QApplication.sendEvent(QApplication.focusWidget() or focusables[0], back_ev)
            self._app.processEvents()
            self.assertIn(QApplication.focusWidget(), focusables)

            widget.overlay.dismiss()
        finally:
            widget.cleanup()
            widget.close()
            widget.deleteLater()
            self._app.processEvents()

    def test_deck_table_counters_typography_and_theme_contrast(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QFont

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        widget = self._track(FlashcardsWidget(workspace=self.ws1))
        now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)
        widget._study_now = now

        # Baralho 1: tem 1 novo, 1 aprendendo, 1 revisar (total=3)
        d_active = widget.store.create_deck("Ativo", now=now)
        widget.store.create_card(d_active.id, "Novo Q", "Novo A", now=now)
        c_learn = widget.store.create_card(d_active.id, "Learn Q", "Learn A", now=now)
        widget.store.review_card(c_learn.id, Rating.GOOD, now=now)  # 10 min -> learning
        c_rev = widget.store.create_card(d_active.id, "Rev Q", "Rev A", now=now - timedelta(days=5))
        widget.store.review_card(c_rev.id, Rating.EASY, now=now - timedelta(days=5))  # 4d -> due now

        # Baralho 2: vazio (todos os contadores = 0)
        widget.store.create_deck("Vazio", now=now)

        # Verifica cabeçalhos centralizados e largura mínima confortável
        for col in (1, 2, 3, 4):
            hdr_item = widget.deck_table.horizontalHeaderItem(col)
            assert hdr_item is not None
            self.assertEqual(hdr_item.textAlignment(), int(Qt.AlignmentFlag.AlignCenter))
            self.assertGreaterEqual(widget.deck_table.columnWidth(col), 88)

        # Tema claro
        widget.apply_theme(theme.palette(theme.LIGHT))
        self._app.processEvents()

        # Linha 0 = "Ativo" (ordem alfabética), Linha 1 = "Vazio"
        light_expected = {
            1: ("#57554e", QFont.Weight.DemiBold),
            2: ("#9a7230", QFont.Weight.DemiBold),
            3: ("#3b6285", QFont.Weight.DemiBold),
            4: ("#2b2a27", QFont.Weight.Medium),
        }
        for col, (hex_color, weight) in light_expected.items():
            active_item = widget.deck_table.item(0, col)
            zero_item = widget.deck_table.item(1, col)
            assert active_item is not None and zero_item is not None
            self.assertEqual(active_item.font().pixelSize(), 14)
            self.assertEqual(active_item.font().weight(), weight)
            self.assertEqual(active_item.foreground().color().name().lower(), hex_color)
            self.assertEqual(zero_item.font().pixelSize(), 14)
            self.assertEqual(zero_item.font().weight(), QFont.Weight.Normal)
            self.assertEqual(zero_item.foreground().color().name().lower(), "#b5b2aa")

        # Tema escuro
        widget.apply_theme(theme.palette(theme.DARK))
        self._app.processEvents()

        dark_expected = {
            1: "#a5aebc",
            2: "#cfa968",
            3: "#8bafd1",
            4: "#dce1ea",
        }
        for col, hex_color in dark_expected.items():
            active_item = widget.deck_table.item(0, col)
            zero_item = widget.deck_table.item(1, col)
            assert active_item is not None and zero_item is not None
            self.assertEqual(active_item.foreground().color().name().lower(), hex_color)
            self.assertEqual(zero_item.foreground().color().name().lower(), "#555c6a")

        # Tema azul-ardósia (BLUE): Total claro, semânticos suaves e bom contraste WCAG sobre editor_bg
        def _rel_luminance(hex_rgb: str) -> float:
            h = hex_rgb.lstrip("#")
            chans = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
            lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in chans]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

        def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
            l1, l2 = _rel_luminance(fg_hex), _rel_luminance(bg_hex)
            hi, lo = max(l1, l2), min(l1, l2)
            return (hi + 0.05) / (lo + 0.05)

        blue_palette = theme.palette(theme.BLUE)
        widget.apply_theme(blue_palette)
        widget.resize(1440, 900)
        widget.show()
        self._app.processEvents()

        blue_expected = {
            1: "#b4cae4",
            2: "#e0b96a",
            3: "#89bbe8",
            4: "#eaf1fa",
        }
        row_bg = blue_palette.editor_bg
        for col, hex_color in blue_expected.items():
            active_item = widget.deck_table.item(0, col)
            zero_item = widget.deck_table.item(1, col)
            assert active_item is not None and zero_item is not None
            fg_hex = active_item.foreground().color().name().lower()
            zero_hex = zero_item.foreground().color().name().lower()
            self.assertEqual(fg_hex, hex_color)
            self.assertEqual(zero_hex, "#6f8cb0")
            self.assertGreaterEqual(
                _contrast_ratio(fg_hex, row_bg),
                4.5,
                f"Low contrast for column {col} ({fg_hex} on {row_bg})",
            )
            self.assertGreaterEqual(
                _contrast_ratio(zero_hex, row_bg),
                3.0,
                f"Low contrast for zero counter ({zero_hex} on {row_bg})",
            )

        # QSS do tema azul usa pílula azul-ardósia/mist-blue harmônica com Statistics
        blue_qss = theme.stylesheet(blue_palette)
        self.assertIn(
            "QPushButton#FlashcardsPrimaryBtn {\n    background-color: #365785;", blue_qss
        )
        self.assertIn(
            "QPushButton#FlashcardsStudyDueBtn {\n    background-color: #89BBE8;", blue_qss
        )
        self.assertIn(
            "QTableWidget QPushButton#FlashcardsStudyRowBtn {\n    background-color: #89BBE8;",
            blue_qss,
        )
        self.assertIn(
            'QTableWidget QPushButton#FlashcardsStudyRowBtn[due="false"] {\n'
            "    background-color: transparent;",
            blue_qss,
        )
        self.assertNotIn(
            "QTableWidget QPushButton#FlashcardsStudyRowBtn {\n    background-color: #e6e9ef;",
            blue_qss,
        )
        self.assertNotIn(
            "QTableWidget QPushButton#FlashcardsStudyRowBtn:disabled {\n    background-color: #262a33;",
            blue_qss,
        )

        # Moldura da tabela abraça as 2 linhas sem esticar um bloco vazio gigante até o fim da janela
        self.assertLess(widget.deck_card.height(), 260)

        # Com muitos baralhos, a moldura limita-se à altura útil da janela (com scroll na tabela)
        for idx in range(25):
            widget.store.create_deck(f"Extra {idx:02d}", now=now)
        widget.refresh()
        self._app.processEvents()
        self.assertLessEqual(widget.deck_card.height(), widget.height())
        self.assertGreater(widget.deck_card.height(), 400)

    def test_deck_table_clean_borders_and_selected_semantic_colors(self) -> None:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QFrame, QStyle, QStyleOptionViewItem

        from mdnotes import theme
        from mdnotes.flashcards import FlashcardsWidget

        widget = self._track(FlashcardsWidget(workspace=self.ws1))
        now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
        widget._study_now = now

        # Cria 2 baralhos; o último ("Sistema Operacional") tem 1 card em Review
        d_first = widget.store.create_deck("Estatuto da UFMS", now=now)
        c1 = widget.store.create_card(d_first.id, "Q1", "A1", now=now - timedelta(days=5))
        widget.store.review_card(c1.id, Rating.EASY, now=now - timedelta(days=5))

        d_last = widget.store.create_deck("Sistema Operacional", now=now)
        c2 = widget.store.create_card(d_last.id, "Q2", "A2", now=now - timedelta(days=5))
        widget.store.review_card(c2.id, Rating.EASY, now=now - timedelta(days=5))

        self.assertEqual(widget.deck_table.frameShape(), QFrame.Shape.NoFrame)
        self.assertFalse(widget.deck_table.showGrid())

        expected_review_by_theme = {
            theme.LIGHT: "#3b6285",
            theme.DARK: "#8bafd1",
            theme.BLUE: "#89bbe8",
        }

        for theme_name, expected_rev_hex in expected_review_by_theme.items():
            pal = theme.palette(theme_name)
            qss = theme.stylesheet(pal)
            # Lista editorial sem gaiola externa, sem fundo cinza-bege no header e sem bordas verticais
            self.assertIn(
                "QFrame#FlashcardsDeckCard {\n    background: transparent;\n"
                "    border: none;\n    border-radius: 0px;\n}",
                qss,
            )
            self.assertIn(
                "QTableWidget#FlashcardsDeckTable::item {\n    padding: 6px 8px;\n"
                "    border: none;\n    border-radius: 0px;\n}",
                qss,
            )
            self.assertIn(
                "QTableWidget#FlashcardsDeckTable QHeaderView::section {\n"
                "    background: transparent;",
                qss,
            )
            self.assertNotIn("QTableWidget#FlashcardsDeckTable QHeaderView::section:first", qss)
            self.assertNotIn("QTableWidget#FlashcardsDeckTable QHeaderView::section:last", qss)

            widget.apply_theme(pal)
            widget.deck_table.selectRow(1)  # Seleciona a última linha ("Sistema Operacional")
            self._app.processEvents()

            # Coluna 5 tem item de fundo para o delegate pintar divisor e seleção na linha inteira
            self.assertIsNotNone(widget.deck_table.item(0, 5))
            self.assertIsNotNone(widget.deck_table.item(1, 5))

            delegate = widget.deck_table.itemDelegate()
            model = widget.deck_table.model()

            # 1) Linha 0 (não última) desenha o divisor hairline 1px na borda inferior (e nenhuma borda vertical)
            img_row0 = QImage(88, 64, QImage.Format.Format_ARGB32)
            img_row0.fill(QColor(pal.editor_bg))
            p0 = QPainter(img_row0)
            opt0 = QStyleOptionViewItem()
            opt0.rect = QRect(0, 0, 88, 64)
            opt0.widget = widget.deck_table
            delegate.paint(p0, opt0, model.index(0, 3))
            p0.end()
            self.assertEqual(
                img_row0.pixelColor(44, 63).name().lower(),
                delegate.divider_color.name().lower(),
            )
            # Nenhuma borda vertical na lateral esquerda/direita da célula
            self.assertEqual(
                img_row0.pixelColor(0, 32).name().lower(),
                QColor(pal.editor_bg).name().lower(),
            )
            self.assertEqual(
                img_row0.pixelColor(87, 32).name().lower(),
                QColor(pal.editor_bg).name().lower(),
            )

            # 2) Última linha (row 1) NÃO desenha divisor inferior
            img_row1 = QImage(88, 64, QImage.Format.Format_ARGB32)
            img_row1.fill(QColor(pal.editor_bg))
            p1 = QPainter(img_row1)
            opt1 = QStyleOptionViewItem()
            opt1.rect = QRect(0, 0, 88, 64)
            opt1.widget = widget.deck_table
            delegate.paint(p1, opt1, model.index(1, 3))
            p1.end()
            self.assertEqual(
                img_row1.pixelColor(44, 63).name().lower(),
                QColor(pal.editor_bg).name().lower(),
            )

            # 3) Com a última linha selecionada, a cor semântica de Review=1 (azul-ardósia) é preservada
            img_sel = QImage(88, 64, QImage.Format.Format_ARGB32)
            img_sel.fill(QColor(pal.editor_bg))
            ps = QPainter(img_sel)
            opt_sel = QStyleOptionViewItem()
            opt_sel.rect = QRect(0, 0, 88, 64)
            opt_sel.widget = widget.deck_table
            opt_sel.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Selected
            delegate.paint(ps, opt_sel, model.index(1, 3))
            ps.end()

            target_rgb = QColor(expected_rev_hex)
            found_semantic_pixel = False
            for y in range(12, 52):
                for x in range(20, 68):
                    c = img_sel.pixelColor(x, y)
                    if (
                        abs(c.red() - target_rgb.red()) <= 35
                        and abs(c.green() - target_rgb.green()) <= 35
                        and abs(c.blue() - target_rgb.blue()) <= 35
                    ):
                        found_semantic_pixel = True
                        break
                if found_semantic_pixel:
                    break
            self.assertTrue(
                found_semantic_pixel,
                f"Expected semantic slate-blue ({expected_rev_hex}) preserved on selected last row in {theme_name}",
            )

    def test_free_review_cram_mode_isolates_sm2_and_stats(self) -> None:
        from datetime import date

        from mdnotes import i18n, theme
        from mdnotes.flashcards import FlashcardsWidget
        from mdnotes.study_stats import build_deck_mastery, build_due_forecast

        widget = self._track(FlashcardsWidget(workspace=self.ws1))
        now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
        widget._study_now = now

        d1 = widget.store.create_deck("Direito", now=now)
        # Card 1: maduro com vencimento futuro (não vence hoje)
        c1 = widget.store.create_card(d1.id, "Maduro Q", "Maduro A", tags="prova, lei8112", now=now)
        widget.store.review_card(c1.id, Rating.EASY, now=now)  # due +4 dias
        # Card 2: também futuro, sem tag #prova
        c2 = widget.store.create_card(d1.id, "Outro Q", "Outro A", tags="extra", now=now)
        widget.store.review_card(c2.id, Rating.EASY, now=now)  # due +4 dias

        # Snapshot completo de SM-2 e estatísticas ANTES do Cram
        before_c1 = widget.store.get_card(c1.id)
        before_c2 = widget.store.get_card(c2.id)
        assert before_c1 is not None and before_c2 is not None
        before_reviews = widget.store.list_review_logs()
        decks_before = widget.store.list_decks(now=now)
        cards_before = widget.store.list_cards()
        mastery_before = build_deck_mastery(decks_before, before_reviews, cards=cards_before)
        forecast_before = build_due_forecast(
            decks_before, date(2026, 12, 30), horizon_days=7, cards=cards_before
        )

        reviewed_signals: list[int] = []
        widget.cardReviewed.connect(reviewed_signals.append)

        # 1) Abre prompt de Revisão Livre e filtra por tag #prova
        widget.prompt_free_review()
        self._app.processEvents()
        self.assertTrue(widget.overlay.is_open)
        tag_idx = widget.overlay.free_review_tag_combo.findData("prova")
        self.assertGreaterEqual(tag_idx, 1)
        widget.overlay.free_review_tag_combo.setCurrentIndex(tag_idx)
        self._app.processEvents()
        self.assertTrue(widget.overlay.submit_free_review())
        self._app.processEvents()

        self.assertTrue(widget.is_cram_study)
        self.assertFalse(widget.cram_mode_badge.isHidden())
        self.assertEqual(widget._current_card.id, c1.id)

        # 2) Marcar AGAIN re-enfileira na sessão temporária sem alterar SM-2
        widget.reveal_answer()
        widget.rate_current_card(Rating.AGAIN, now=now)
        self._app.processEvents()
        self.assertTrue(widget.is_cram_study)
        self.assertIsNotNone(widget._current_card)
        self.assertEqual(widget._current_card.id, c1.id)

        # 3) Marcar GOOD avança e conclui sessão Cram
        widget.reveal_answer()
        widget.rate_current_card(Rating.GOOD, now=now)
        self._app.processEvents()
        self.assertIsNone(widget._current_card)
        self.assertEqual(widget.action_stack.currentIndex(), 2)

        # 4) Isolamento estrito: SM-2, review_logs, Deck Mastery e Pending Forecast idênticos
        after_c1 = widget.store.get_card(c1.id)
        after_c2 = widget.store.get_card(c2.id)
        assert after_c1 is not None and after_c2 is not None
        for b, a in ((before_c1, after_c1), (before_c2, after_c2)):
            self.assertEqual(a.state, b.state)
            self.assertEqual(a.step, b.step)
            self.assertEqual(a.ease_factor, b.ease_factor)
            self.assertEqual(a.interval, b.interval)
            self.assertEqual(a.repetitions, b.repetitions)
            self.assertEqual(a.lapses, b.lapses)
            self.assertEqual(a.due_at, b.due_at)

        self.assertEqual(reviewed_signals, [])
        self.assertEqual(len(widget.store.list_review_logs()), len(before_reviews))
        decks_after = widget.store.list_decks(now=now)
        cards_after = widget.store.list_cards()
        self.assertEqual(
            build_deck_mastery(decks_after, widget.store.list_review_logs(), cards=cards_after),
            mastery_before,
        )
        self.assertEqual(
            build_due_forecast(decks_after, date(2026, 12, 30), horizon_days=7, cards=cards_after),
            forecast_before,
        )

        # 5) Modo expandido + saída limpa para baralhos
        self.assertTrue(widget.start_free_review(deck_id=d1.id, shuffle=False))
        widget.set_scratchpad_expanded(True)
        self._app.processEvents()
        self.assertTrue(widget.scratchpad.is_expanded)
        widget.expanded_back_btn.click()
        self._app.processEvents()
        self.assertFalse(widget.is_studying)
        self.assertFalse(widget.is_cram_study)
        self.assertTrue(widget.cram_mode_badge.isHidden())

        # 6) Paridade i18n en / pt_BR e 3 temas
        for key in (
            "flashcards.free_review.btn",
            "flashcards.free_review.badge",
            "flashcards.free_review.title",
            "flashcards.ctx.free_review",
        ):
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            self.assertIn("QLabel#FlashcardsCramBadge", qss)


class CardFormattingTests(unittest.TestCase):
    def test_detection_escaping_markdown_lists_code_and_cloze(self) -> None:
        from mdnotes import theme
        from mdnotes.flashcards import (
            has_card_formatting,
            render_card_html,
            strip_card_formatting,
        )

        # Texto puro e fórmulas com '*' cercado por espaços NÃO ativam RichText
        self.assertFalse(has_card_formatting("Segunda lei de Newton?"))
        self.assertFalse(has_card_formatting("F = m * a"))
        self.assertFalse(has_card_formatting("2 * 3 * 4 = 24"))

        # Sintaxes suportadas ativam formatação
        for sample in (
            "**negrito**",
            "*itálico*",
            "~~riscado~~",
            "==destaque==",
            "`O(n log n)`",
            "{{c1::resposta}}",
            "- item 1",
            "1. passo 1",
            "```\nx = 1\n```",
        ):
            self.assertTrue(has_card_formatting(sample), f"Falhou em detectar: {sample}")

        # Escapa HTML malicioso e preserva '*' dentro de código inline
        rendered = render_card_html(
            "<script>alert(1)</script> **a < b** *it* ~~old~~ `x * y`",
            palette=theme.palette(theme.LIGHT),
        )
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn("<b>a &lt; b</b>", rendered)
        self.assertIn("<i>it</i>", rendered)
        self.assertIn("<s>old</s>", rendered)
        self.assertIn("x * y</code>", rendered)

        # Cloze sem dica -> […] antes de revelar e resposta depois
        hidden = render_card_html(
            "Capital: {{c1::Brasília}}",
            palette=theme.palette(theme.DARK),
            reveal_cloze=False,
        )
        shown = render_card_html(
            "Capital: {{c1::Brasília}}",
            palette=theme.palette(theme.DARK),
            reveal_cloze=True,
        )
        self.assertIn("[…]", hidden)
        self.assertNotIn("Brasília", hidden)
        self.assertIn("Brasília", shown)

        # strip_card_formatting limpa todos os marcadores
        self.assertEqual(
            strip_card_formatting("**Frente** com `código`, ==destaque== e {{c1::cloze::dica}}"),
            "Frente com código, destaque e cloze",
        )

    def test_cloze_supports_colons_and_escaped_double_colons(self) -> None:
        from mdnotes import theme
        from mdnotes.flashcards.formatting import render_card_html, strip_card_formatting

        pal = theme.palette(theme.LIGHT)

        # Dois-pontos simples livres na resposta (horário, URL, slice com dica)
        self.assertEqual(strip_card_formatting("Horário: {{c1::10:30}}"), "Horário: 10:30")
        self.assertEqual(
            strip_card_formatting("Site: {{c1::https://example.com}}"),
            "Site: https://example.com",
        )
        self.assertEqual(
            strip_card_formatting("Slice: {{c1::a[1:3]::fatiamento}}"),
            "Slice: a[1:3]",
        )
        hidden_slice = render_card_html("{{c1::a[1:3]::fatiamento}}", palette=pal, reveal_cloze=False)
        shown_slice = render_card_html("{{c1::a[1:3]::fatiamento}}", palette=pal, reveal_cloze=True)
        self.assertIn("[fatiamento]", hidden_slice)
        self.assertIn("a[1:3]", shown_slice)

        # Múltiplos :: -> rsplit("::", 1) separa resposta com :: e dica final
        hidden_cpp = render_card_html(
            "{{c1::std::vector::container C++}}", palette=pal, reveal_cloze=False
        )
        shown_cpp = render_card_html(
            "{{c1::std::vector::container C++}}", palette=pal, reveal_cloze=True
        )
        self.assertIn("[container C++]", hidden_cpp)
        self.assertIn("std::vector", shown_cpp)
        self.assertEqual(strip_card_formatting("{{c1::std::vector::container C++}}"), "std::vector")

        # :: literal sem dica via escape \:: ou dentro de crases
        shown_esc = render_card_html(r"{{c1::std\::vector}}", palette=pal, reveal_cloze=True)
        hidden_esc = render_card_html(r"{{c1::std\::vector}}", palette=pal, reveal_cloze=False)
        self.assertIn("std::vector", shown_esc)
        self.assertIn("[…]", hidden_esc)
        self.assertEqual(strip_card_formatting(r"{{c1::std\::vector}}"), "std::vector")

        shown_code = render_card_html("{{c1::`std::vector`}}", palette=pal, reveal_cloze=True)
        self.assertIn("std::vector</code>", shown_code)

    def test_list_decks_respects_learning_due_at_cutoff(self) -> None:
        import shutil
        import tempfile
        from datetime import datetime, timedelta, timezone
        from pathlib import Path

        from mdnotes.flashcards.scheduler import Rating
        from mdnotes.flashcards.store import FlashcardStore

        ws = Path(tempfile.mkdtemp(prefix="fc_due_"))
        store = FlashcardStore()
        try:
            store.set_workspace(ws)
            now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
            deck = store.create_deck("Cutoff", now=now)
            card = store.create_card(deck.id, "P", "R", now=now)
            # Coloca o card em learning vencendo em +45 min (fora da janela learn-ahead de 20 min)
            store.review_card(card.id, Rating.GOOD, now=now)
            far_due = (now + timedelta(minutes=45)).isoformat()
            assert store._conn is not None
            store._conn.execute("UPDATE cards SET due_at = ? WHERE id = ?", (far_due, card.id))
            store._conn.commit()

            decks = store.list_decks(now=now)
            self.assertEqual(len(decks), 1)
            self.assertEqual(decks[0].learning_count, 0)
            self.assertEqual(decks[0].due_total, 0)
            self.assertEqual(store.get_due_cards(deck.id, now=now, learn_ahead_minutes=20), [])

            # Com janela de 60 min, ambos list_decks e get_due_cards enxergam o card
            decks_60 = store.list_decks(now=now, learn_ahead_minutes=60)
            self.assertEqual(decks_60[0].learning_count, 1)
            self.assertEqual(len(store.get_due_cards(deck.id, now=now, learn_ahead_minutes=60)), 1)
        finally:
            store.close()
            shutil.rmtree(ws, ignore_errors=True)

    def test_scheduler_hard_progresses_from_one_day_and_relearning_again_aligned(self) -> None:
        from datetime import datetime, timedelta, timezone

        from mdnotes.flashcards.scheduler import (
            DEFAULT_EASE_FACTOR,
            STATE_RELEARNING,
            STATE_REVIEW,
            Rating,
            ScheduleState,
            schedule_card,
        )

        now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)

        # REVIEW + HARD com intervalo 1.0 dia deve progredir para 2.0 dias (não estagnar em 1.0)
        res_hard = schedule_card(
            ScheduleState(
                state=STATE_REVIEW,
                step=0,
                ease_factor=DEFAULT_EASE_FACTOR,
                interval=1.0,
                repetitions=1,
                lapses=0,
                due_at=now,
            ),
            Rating.HARD,
            now=now,
        )
        self.assertEqual(res_hard.state, STATE_REVIEW)
        self.assertEqual(res_hard.interval, 2.0)

        # RELEARNING + AGAIN deve usar RELEARNING_STEPS_MINUTES[0] (10 min), alinhado com REVIEW + AGAIN
        res_again = schedule_card(
            ScheduleState(
                state=STATE_RELEARNING,
                step=0,
                ease_factor=2.3,
                interval=10 / 1440.0,
                repetitions=0,
                lapses=1,
                due_at=now,
            ),
            Rating.AGAIN,
            now=now,
        )
        self.assertEqual(res_again.state, STATE_RELEARNING)
        self.assertEqual(res_again.due_at, now + timedelta(minutes=10))


class UnifiedStudySessionTests(unittest.TestCase):
    """Testes para o modo de revisão unificada ('Estudar pendentes de hoje')."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget

        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)
        self.now = datetime(2026, 12, 14, 14, 0, 0, tzinfo=timezone.utc)
        self.widget = FlashcardsWidget(workspace=self.workspace)
        self.widget._study_now = self.now
        self.store = self.widget.store

    def tearDown(self) -> None:
        self.widget.cleanup()
        self.widget.deleteLater()
        self._tmp.cleanup()

    def test_store_collects_due_cards_across_multiple_decks_and_excludes_future(self) -> None:
        d_redes = self.store.create_deck("Redes", now=self.now)
        d_lei = self.store.create_deck("Lei 8112", now=self.now)
        d_algo = self.store.create_deck("Algoritmos", now=self.now)

        # Novos em Redes e Lei 8112
        c_new1 = self.store.create_card(d_redes.id, "TCP vs UDP?", "Confiável vs sem conexão", now=self.now)
        c_new2 = self.store.create_card(d_lei.id, "Art. 1º Lei 8112?", "Regime jurídico dos servidores", now=self.now)
        # Revisão vencida em Algoritmos
        c_rev_due = self.store.create_card(
            d_algo.id,
            "Complexidade Merge Sort?",
            "O(n log n)",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                interval=3.0,
                repetitions=2,
                due_at=self.now - timedelta(hours=2),
            ),
            now=self.now,
        )
        # Revisão futura em Redes (NÃO deve aparecer hoje)
        c_rev_future = self.store.create_card(
            d_redes.id,
            "Porta HTTPS?",
            "443",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                interval=5.0,
                repetitions=2,
                due_at=self.now + timedelta(days=3),
            ),
            now=self.now,
        )
        # Aprendendo dentro da janela learn-ahead (5 min no futuro)
        c_learn_ahead = self.store.create_card(
            d_lei.id,
            "Prazo posse?",
            "30 dias",
            schedule=ScheduleState(
                state=STATE_LEARNING,
                step=1,
                due_at=self.now + timedelta(minutes=5),
            ),
            now=self.now,
        )

        due_now = self.store.get_all_due_cards(now=self.now, learn_ahead_minutes=0)
        due_now_ids = [c.id for c in due_now]
        self.assertEqual(set(due_now_ids), {c_new1.id, c_new2.id, c_rev_due.id})
        self.assertNotIn(c_rev_future.id, due_now_ids)
        self.assertNotIn(c_learn_ahead.id, due_now_ids)
        # Prioridade SM-2: revisão vencida antes dos novos
        self.assertEqual(due_now[0].id, c_rev_due.id)
        self.assertEqual(due_now[0].deck_name, "Algoritmos")

        due_with_ahead = self.store.get_all_due_cards(now=self.now, learn_ahead_minutes=20)
        self.assertEqual(
            set(c.id for c in due_with_ahead),
            {c_new1.id, c_new2.id, c_rev_due.id, c_learn_ahead.id},
        )
        # Prioridade SM-2: aprendendo -> revisão -> novos
        self.assertEqual(due_with_ahead[0].id, c_learn_ahead.id)
        self.assertEqual(due_with_ahead[1].id, c_rev_due.id)

    def test_shuffle_study_queue_preserves_priority_and_supports_full_mix(self) -> None:
        import random

        from mdnotes.flashcards.scheduler import shuffle_study_queue

        d1 = self.store.create_deck("Redes", now=self.now)
        d2 = self.store.create_deck("Lei 8112", now=self.now)

        learn_cards = [
            self.store.create_card(
                d1.id if i % 2 == 0 else d2.id,
                f"Learn {i}",
                f"Ans L{i}",
                schedule=ScheduleState(state=STATE_LEARNING, due_at=self.now),
                now=self.now,
            )
            for i in range(3)
        ]
        rev_cards = [
            self.store.create_card(
                d1.id if i % 2 == 0 else d2.id,
                f"Rev {i}",
                f"Ans R{i}",
                schedule=ScheduleState(state=STATE_REVIEW, interval=2.0, repetitions=1, due_at=self.now),
                now=self.now,
            )
            for i in range(4)
        ]
        new_cards = [
            self.store.create_card(
                d1.id if i % 2 == 0 else d2.id,
                f"New {i}",
                f"Ans N{i}",
                now=self.now,
            )
            for i in range(5)
        ]

        ordered = self.store.get_all_due_cards(now=self.now)
        self.assertEqual(len(ordered), 12)

        shuffled = self.store.get_all_due_cards(
            now=self.now,
            shuffle=True,
            preserve_priority=True,
            rng=random.Random(42),
        )
        self.assertEqual({c.id for c in shuffled}, {c.id for c in ordered})
        # Mantém blocos de prioridade: 3 learning -> 4 review -> 5 new
        self.assertEqual({c.id for c in shuffled[:3]}, {c.id for c in learn_cards})
        self.assertEqual({c.id for c in shuffled[3:7]}, {c.id for c in rev_cards})
        self.assertEqual({c.id for c in shuffled[7:]}, {c.id for c in new_cards})
        # Ordem embaralhada difere da ordem determinística original
        self.assertNotEqual([c.id for c in shuffled], [c.id for c in ordered])

        # Mistura completa (preserve_priority=False) pode intercalar estados diferentes
        full_mix = shuffle_study_queue(ordered, preserve_priority=False, rng=random.Random(7))
        self.assertEqual({c.id for c in full_mix}, {c.id for c in ordered})
        self.assertNotEqual([c.id for c in full_mix[:3]], [c.id for c in learn_cards])

    def test_study_due_button_count_and_enabled_state(self) -> None:
        # Sem baralhos -> 0 pendentes e desabilitado
        self.widget.refresh(now=self.now)
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (0)")
        self.assertFalse(self.widget.study_due_btn.isEnabled())

        # Baralho vazio -> ainda 0 pendentes e desabilitado
        d1 = self.store.create_deck("Redes", now=self.now)
        d2 = self.store.create_deck("Lei 8112", now=self.now)
        self.widget.refresh(now=self.now)
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (0)")
        self.assertFalse(self.widget.study_due_btn.isEnabled())

        # Card apenas no futuro -> continua 0 e desabilitado
        self.store.create_card(
            d1.id,
            "Futuro",
            "Amanha",
            schedule=ScheduleState(state=STATE_REVIEW, interval=2.0, repetitions=1, due_at=self.now + timedelta(days=2)),
            now=self.now,
        )
        self.widget.refresh(now=self.now)
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (0)")
        self.assertFalse(self.widget.study_due_btn.isEnabled())

        # Adiciona 2 novos + 1 aprendendo + 1 revisão vencida entre os dois baralhos -> total 4
        c1 = self.store.create_card(d1.id, "Q1", "A1", now=self.now)
        c2 = self.store.create_card(d2.id, "Q2", "A2", now=self.now)
        c3 = self.store.create_card(
            d1.id,
            "Q3",
            "A3",
            schedule=ScheduleState(state=STATE_LEARNING, due_at=self.now + timedelta(minutes=5)),
            now=self.now,
        )
        c4 = self.store.create_card(
            d2.id,
            "Q4",
            "A4",
            schedule=ScheduleState(state=STATE_REVIEW, interval=1.0, repetitions=1, due_at=self.now - timedelta(hours=1)),
            now=self.now,
        )
        self.widget.refresh(now=self.now)
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (4)")
        self.assertTrue(self.widget.study_due_btn.isEnabled())

        # Após revisar todos como Fácil, volta para 0 e desabilita
        for cid in (c1.id, c2.id, c3.id, c4.id):
            self.store.review_card(cid, Rating.EASY, now=self.now)
        self.widget.refresh(now=self.now)
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (0)")
        self.assertFalse(self.widget.study_due_btn.isEnabled())

    def test_unified_study_session_deck_badge_shuffling_and_sm2_updates(self) -> None:
        import random

        d_redes = self.store.create_deck("Redes", now=self.now)
        d_lei = self.store.create_deck("Lei 8112", now=self.now)

        cards_redes = [
            self.store.create_card(d_redes.id, f"Redes Q{i}", f"Redes A{i}", now=self.now)
            for i in range(3)
        ]
        cards_lei = [
            self.store.create_card(d_lei.id, f"Lei Q{i}", f"Lei A{i}", now=self.now)
            for i in range(3)
        ]
        all_ids = {c.id for c in (*cards_redes, *cards_lei)}
        origin_deck_by_id = {c.id: c.deck_id for c in (*cards_redes, *cards_lei)}

        finished_events: list[int] = []
        self.widget.studyFinished.connect(finished_events.append)
        self.widget._study_rng = random.Random(123)
        self.widget.refresh(now=self.now)
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (6)")

        # Inicia sessão clicando no botão do cabeçalho
        self.widget.study_due_btn.click()
        self.assertTrue(self.widget.is_studying)
        self.assertTrue(self.widget.is_unified_study)
        self.assertEqual(self.widget.study_deck_label.text(), "Study due")

        seen_order: list[int] = []
        seen_badges: list[str] = []
        first_card_id: int | None = None

        # Avalia o primeiro card como AGAIN (volta depois via learn-ahead) e os demais como EASY
        steps = 0
        while self.widget.current_card is not None and steps < 20:
            card = self.widget.current_card
            self.assertFalse(self.widget.card_deck_badge.isHidden())
            self.assertEqual(self.widget.card_deck_badge.text(), card.deck_name)
            seen_order.append(card.id)
            seen_badges.append(card.deck_name)

            self.widget.reveal_answer()
            if first_card_id is None:
                first_card_id = card.id
                self.widget.rate_current_card(Rating.AGAIN, now=self.now)
            else:
                self.widget.rate_current_card(Rating.EASY, now=self.now)
            steps += 1

        # Todos os 6 cards foram visitados, e o primeiro card (AGAIN) reapareceu no final
        self.assertEqual(set(seen_order), all_ids)
        self.assertEqual(len(seen_order), 7)
        self.assertEqual(seen_order[-1], first_card_id)
        self.assertIn("Redes", seen_badges)
        self.assertIn("Lei 8112", seen_badges)

        # Sessão finalizada: badge oculto, signal emitido com 0, contadores e botão zerados
        self.assertIsNone(self.widget.current_card)
        self.assertTrue(self.widget.card_deck_badge.isHidden())
        self.assertEqual(finished_events, [0])
        self.assertEqual(self.widget.study_due_btn.text(), "Study due (0)")
        self.assertFalse(self.widget.study_due_btn.isEnabled())

        # Cada card foi atualizado pelo SM-2 dentro do seu baralho original
        for cid in all_ids:
            updated = self.store.get_card(cid)
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertEqual(updated.deck_id, origin_deck_by_id[cid])
            self.assertEqual(updated.state, STATE_REVIEW)
            self.assertEqual(updated.repetitions, 1)
            self.assertGreater(updated.due_at, self.now)

        # Contadores dos baralhos na tabela refletem 0 pendentes
        for deck in self.store.list_decks(now=self.now):
            self.assertEqual(deck.due_total, 0)

    def test_single_deck_study_hides_deck_badge(self) -> None:
        d = self.store.create_deck("Redes", now=self.now)
        self.store.create_card(d.id, "O que é DNS?", "Sistema de nomes de domínio", now=self.now)
        self.widget.refresh(now=self.now)

        self.widget.start_study(d.id, now=self.now)
        self.assertTrue(self.widget.is_studying)
        self.assertFalse(self.widget.is_unified_study)
        self.assertIsNotNone(self.widget.current_card)
        self.assertTrue(self.widget.card_deck_badge.isHidden())

    def test_statistics_modal_display_themes_and_difficult_drill_session(self) -> None:
        from mdnotes.theme import DARK, LIGHT, PALETTES

        d_hard = self.store.create_deck("Direito Constitucional", now=self.now)
        d_easy = self.store.create_deck("Informática", now=self.now)

        # Card difícil (já agendado para o futuro, mas com lapses=2 e ease=1.9)
        c_hard_1 = self.store.create_card(
            d_hard.id,
            "Art. 5º — **Remédios constitucionais**",
            "HC, HD, MS, MI, Ação Popular",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=1.9,
                interval=3.0,
                repetitions=2,
                lapses=2,
                due_at=self.now + timedelta(days=3),
            ),
            now=self.now,
        )
        # Segundo card difícil com 1 lapse
        c_hard_2 = self.store.create_card(
            d_hard.id,
            "Cláusulas pétreas",
            "Art. 60, §4º",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=2.2,
                interval=5.0,
                repetitions=2,
                lapses=1,
                due_at=self.now + timedelta(days=5),
            ),
            now=self.now,
        )
        # Card consolidado fácil (não deve aparecer nos difíceis)
        c_easy = self.store.create_card(
            d_easy.id,
            "O que é HTTP?",
            "Protocolo de transferência de hipertexto",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=2.65,
                interval=14.0,
                repetitions=4,
                lapses=0,
                due_at=self.now + timedelta(days=14),
            ),
            now=self.now,
        )
        # Registra algumas revisões para popular taxa de retenção e acerto
        self.store.review_card(c_easy.id, Rating.EASY, now=self.now)
        self.store.review_card(c_hard_1.id, Rating.HARD, now=self.now)

        self.widget.apply_theme(PALETTES[LIGHT])
        self.widget.refresh(now=self.now)

        # Ação "Statistics" no menu "···" do cabeçalho abre o modal
        self.assertTrue(self.widget.stats_action.isEnabled())
        self.assertEqual(self.widget.stats_action.text(), "Statistics")
        self.widget.stats_action.trigger()

        self.assertTrue(self.widget.overlay.is_open)
        self.assertEqual(self.widget.overlay.title_label.text(), "Estatísticas de Estudo")
        self.assertIn("50,0%", self.widget.overlay.stats_retention_badge.text())
        self.assertIn("2 revisões", self.widget.overlay.stats_retention_badge.text())

        # Dimensões responsivas: 860px em 1080p e altura máxima de 80% da janela
        from PySide6.QtGui import QFont

        self.widget.resize(1280, 960)
        self.widget.overlay._sync_host()
        self.widget.overlay._update_panel_dimensions(self.widget.overlay._PAGE_STATS)
        self.assertEqual(self.widget.overlay.panel.width(), 860)
        self.assertEqual(self.widget.overlay.panel.maximumHeight(), int(960 * 0.80))

        # Em janelas mais estreitas, respeita teto de 90% da largura
        self.widget.resize(720, 640)
        self.widget.overlay._sync_host()
        self.widget.overlay._update_panel_dimensions(self.widget.overlay._PAGE_STATS)
        self.assertLessEqual(self.widget.overlay.panel.width(), int(720 * 0.90))
        self.widget.resize(1280, 960)
        self.widget.overlay._sync_host()
        self.widget.overlay._update_panel_dimensions(self.widget.overlay._PAGE_STATS)

        # Bloco 2: baralhos ordenados por dificuldade (Direito Constitucional primeiro)
        deck_tbl = self.widget.overlay.stats_deck_table
        self.assertEqual(deck_tbl.rowCount(), 2)
        self.assertEqual(deck_tbl.item(0, 0).text(), "Direito Constitucional")
        self.assertEqual(deck_tbl.item(1, 0).text(), "Informática")
        self.assertGreaterEqual(deck_tbl.rowHeight(0), 34)

        # Tipografia: sans-serif nos nomes, mono 13px com PreferAntialias nos números
        self.assertFalse(deck_tbl.item(0, 0).font().fixedPitch())
        self.assertEqual(deck_tbl.item(0, 0).font().pixelSize(), 13)
        self.assertTrue(deck_tbl.item(0, 2).font().fixedPitch())
        self.assertEqual(deck_tbl.item(0, 2).font().pixelSize(), 13)
        self.assertTrue(
            bool(deck_tbl.item(0, 2).font().styleStrategy() & QFont.StyleStrategy.PreferAntialias)
        )
        # Cor suavizada de destaque de dificuldade no tema claro (#b45309)
        self.assertEqual(deck_tbl.item(0, 2).foreground().color().name(), "#b45309")

        # Bloco 3: cards mais difíceis (Top 10) exibe os 2 cards difíceis sem o fácil
        diff_tbl = self.widget.overlay.stats_difficult_table
        self.assertEqual(diff_tbl.rowCount(), 2)
        self.assertGreaterEqual(diff_tbl.rowHeight(0), 34)
        self.assertEqual(diff_tbl.item(0, 0).text(), "Direito Constitucional")
        self.assertEqual(diff_tbl.item(0, 1).text(), "Art. 5º — Remédios constitucionais")
        self.assertEqual(diff_tbl.item(1, 1).text(), "Cláusulas pétreas")
        self.assertTrue(self.widget.overlay.stats_train_difficult_btn.isEnabled())

        # Alterna para tema escuro com o modal aberto -> destaque suavizado #fbbf24
        self.widget.apply_theme(PALETTES[DARK])
        self.assertTrue(self.widget.overlay.is_open)
        self.assertEqual(deck_tbl.item(0, 2).foreground().color().name(), "#fbbf24")
        self.assertEqual(diff_tbl.item(0, 2).foreground().color().name(), "#fbbf24")

        # Clica em "Treinar difíceis" para iniciar sessão focada apenas nesses 2 cards
        finished_events: list[int] = []
        self.widget.studyFinished.connect(finished_events.append)
        self.widget.overlay.stats_train_difficult_btn.click()

        self.assertFalse(self.widget.overlay.is_open)
        self.assertTrue(self.widget.is_studying)
        self.assertTrue(self.widget.is_difficult_study)
        self.assertEqual(self.widget.study_deck_label.text(), "Hard cards drill")
        self.assertIsNotNone(self.widget.current_card)
        assert self.widget.current_card is not None
        self.assertEqual(self.widget.current_card.id, c_hard_1.id)
        self.assertFalse(self.widget.card_deck_badge.isHidden())
        self.assertEqual(self.widget.card_deck_badge.text(), "Direito Constitucional")

        # Responde o 1º card como AGAIN -> volta para o fim da fila de treino
        self.widget.reveal_answer()
        self.widget.rate_current_card(Rating.AGAIN, now=self.now)
        self.assertIsNotNone(self.widget.current_card)
        assert self.widget.current_card is not None
        self.assertEqual(self.widget.current_card.id, c_hard_2.id)

        # Responde o 2º card como GOOD -> volta para o 1º card (que teve AGAIN)
        self.widget.reveal_answer()
        self.widget.rate_current_card(Rating.GOOD, now=self.now)
        self.assertIsNotNone(self.widget.current_card)
        assert self.widget.current_card is not None
        self.assertEqual(self.widget.current_card.id, c_hard_1.id)

        # Responde o 1º card como GOOD -> conclui sessão de treino de difíceis
        self.widget.reveal_answer()
        self.widget.rate_current_card(Rating.GOOD, now=self.now)
        self.assertIsNone(self.widget.current_card)
        self.assertEqual(finished_events, [0])
        self.assertIn("hard cards", self.widget.done_label.text())


class StudyStatisticsTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.store import FlashcardStore

        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name) / "ws_stats"
        self.ws.mkdir()
        self.now = datetime(2026, 12, 14, 15, 0, 0, tzinfo=timezone.utc)
        self.store = FlashcardStore(self.ws)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_review_log_records_all_ratings_and_tracks_lapses_on_again_and_hard(self) -> None:
        deck = self.store.create_deck("Algoritmos", now=self.now)
        card = self.store.create_card(deck.id, "Complexidade DFS?", "O(V + E)", now=self.now)

        # 1) Novo -> AGAIN incrementa lapses (1) e grava log 'again'
        t1 = self.now
        c1 = self.store.review_card(card.id, Rating.AGAIN, now=t1)
        self.assertEqual(c1.lapses, 1)

        # 2) Learning -> HARD incrementa lapses (2) e grava log 'hard'
        t2 = self.now + timedelta(minutes=2)
        c2 = self.store.review_card(card.id, Rating.HARD, now=t2)
        self.assertEqual(c2.lapses, 2)

        # 3) Learning -> EASY gradua para review sem incrementar lapses (2) e sobe ease_factor
        t3 = self.now + timedelta(minutes=8)
        c3 = self.store.review_card(card.id, Rating.EASY, now=t3)
        self.assertEqual(c3.lapses, 2)
        self.assertGreater(c3.ease_factor, DEFAULT_EASE_FACTOR)

        # 4) Review -> HARD incrementa lapses (3) e reduz ease_factor
        t4 = self.now + timedelta(days=4)
        c4 = self.store.review_card(card.id, Rating.HARD, now=t4)
        self.assertEqual(c4.lapses, 3)
        self.assertLess(c4.ease_factor, c3.ease_factor)

        # 5) Review -> GOOD mantém lapses (3) e grava log 'good'
        t5 = self.now + timedelta(days=10)
        c5 = self.store.review_card(card.id, Rating.GOOD, now=t5)
        self.assertEqual(c5.lapses, 3)

        logs = self.store.list_review_logs(card_id=card.id)
        self.assertEqual(len(logs), 5)
        self.assertEqual([e.rating for e in logs], ["again", "hard", "easy", "hard", "good"])
        self.assertEqual([e.reviewed_at for e in logs], [t1, t2, t3, t4, t5])
        self.assertTrue(all(e.card_id == card.id and e.deck_id == deck.id for e in logs))
        self.assertAlmostEqual(logs[2].ease_factor, c3.ease_factor, places=4)
        self.assertAlmostEqual(logs[3].ease_factor, c4.ease_factor, places=4)

    def test_mastery_counts_retention_rate_and_deck_difficulty_ordering(self) -> None:
        d_hard = self.store.create_deck("Física", now=self.now)
        d_mid = self.store.create_deck("História", now=self.now)
        d_easy = self.store.create_deck("Inglês", now=self.now)
        d_empty = self.store.create_deck("Vazio", now=self.now)

        # Física: 1 card em aprendizagem (< 7d) com ease baixo e 3 lapses
        c_phys = self.store.create_card(
            d_hard.id,
            "2ª Lei de Newton",
            "F = m·a",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=1.8,
                interval=3.0,
                repetitions=2,
                lapses=2,
                due_at=self.now,
            ),
            now=self.now,
        )
        # História: 1 card novo + 1 card em aprendizagem (interval=6 < 7)
        self.store.create_card(d_mid.id, "Proclamação da República", "1889", now=self.now)
        c_hist = self.store.create_card(
            d_mid.id,
            "Independência do Brasil",
            "1822",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=2.2,
                interval=6.0,
                repetitions=2,
                lapses=1,
                due_at=self.now,
            ),
            now=self.now,
        )
        # Inglês: 1 card consolidado (interval=12 >= 7)
        c_eng = self.store.create_card(
            d_easy.id,
            "Ubiquitous",
            "Presente em toda parte",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=2.7,
                interval=12.0,
                repetitions=4,
                lapses=0,
                due_at=self.now,
            ),
            now=self.now,
        )

        # Revisões: 1 again (Física), 1 good (História), 2 easy (Inglês) -> 3/4 = 75.0% retenção
        self.store.review_card(c_phys.id, Rating.AGAIN, now=self.now)
        self.store.review_card(c_hist.id, Rating.GOOD, now=self.now)
        self.store.review_card(c_eng.id, Rating.EASY, now=self.now)
        self.store.review_card(c_eng.id, Rating.EASY, now=self.now + timedelta(days=1))

        stats = self.store.get_study_statistics()
        self.assertEqual(stats.total_cards, 4)
        self.assertEqual(stats.new_cards, 1)
        # c_phys está em relearning (interval < 7), c_hist foi para review com interval=13 >= 7
        self.assertEqual(stats.learning_cards, 1)
        self.assertEqual(stats.consolidated_cards, 2)
        self.assertEqual(stats.total_reviews, 4)
        self.assertEqual(stats.positive_reviews, 3)
        self.assertEqual(stats.retention_rate, 75.0)

        # Ordem por dificuldade: Física (ease ~1.6) -> História (ease ~2.35) -> Inglês (ease 3.0) -> Vazio
        ordered_ids = [ds.deck_id for ds in stats.deck_stats]
        self.assertEqual(ordered_ids, [d_hard.id, d_mid.id, d_easy.id, d_empty.id])

        phys_stats = stats.deck_stats[0]
        self.assertEqual(phys_stats.total_cards, 1)
        self.assertAlmostEqual(phys_stats.avg_ease_factor, 1.6, places=2)
        self.assertEqual(phys_stats.accuracy_rate, 0.0)
        self.assertEqual(phys_stats.total_lapses, 3)

        eng_stats = stats.deck_stats[2]
        self.assertEqual(eng_stats.accuracy_rate, 100.0)
        self.assertEqual(eng_stats.total_lapses, 0)

        empty_stats = stats.deck_stats[3]
        self.assertEqual(empty_stats.total_cards, 0)
        self.assertIsNone(empty_stats.accuracy_rate)

    def test_difficult_cards_top_10_selection_and_ordering(self) -> None:
        deck = self.store.create_deck("Medicina", now=self.now)

        # 2 cards fáceis / intocados (NÃO devem aparecer)
        self.store.create_card(deck.id, "Card novo", "Resposta", now=self.now)
        self.store.create_card(
            deck.id,
            "Card fácil",
            "Resposta",
            schedule=ScheduleState(
                state=STATE_REVIEW,
                ease_factor=2.8,
                interval=20.0,
                repetitions=5,
                lapses=0,
                due_at=self.now + timedelta(days=20),
            ),
            now=self.now,
        )

        # 12 cards difíceis variados (lapses > 0 ou ease_factor < 2.5)
        created_ids: list[int] = []
        for idx in range(12):
            lapses = idx // 3  # 0,0,0, 1,1,1, 2,2,2, 3,3,3
            ease = round(2.4 - (idx % 3) * 0.25, 2)  # 2.4, 2.15, 1.9
            c = self.store.create_card(
                deck.id,
                f"Difícil {idx}",
                f"Resp {idx}",
                schedule=ScheduleState(
                    state=STATE_REVIEW,
                    ease_factor=ease,
                    interval=4.0,
                    repetitions=2,
                    lapses=lapses,
                    due_at=self.now + timedelta(days=4),
                ),
                now=self.now,
            )
            created_ids.append(c.id)

        top10 = self.store.get_difficult_cards(limit=10)
        self.assertEqual(len(top10), 10)
        # Primeiro deve ser o card com mais lapses (3) e menor ease_factor (1.9 -> idx=11)
        self.assertEqual(top10[0].id, created_ids[11])
        self.assertEqual(top10[0].lapses, 3)
        self.assertAlmostEqual(top10[0].ease_factor, 1.9, places=2)
        # Segundo: lapses=3, ease=2.15 -> idx=10
        self.assertEqual(top10[1].id, created_ids[10])
        # Todos os retornados satisfazem lapses > 0 ou ease_factor < 2.5
        for card in top10:
            self.assertTrue(card.lapses > 0 or card.ease_factor < DEFAULT_EASE_FACTOR)
        # Ordenação monotônica por (-lapses, ease_factor)
        keys = [(-c.lapses, c.ease_factor) for c in top10]
        self.assertEqual(keys, sorted(keys))


class EditorialDeckListTests(unittest.TestCase):
    """Testes do redesign minimalista e editorial da tela inicial de baralhos."""

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        from PySide6.QtWidgets import QApplication

        from mdnotes.flashcards import FlashcardsWidget

        self._app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name)
        self.now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
        self.widget = FlashcardsWidget(workspace=self.ws)
        self.widget._study_now = self.now
        self.store = self.widget.store

    def tearDown(self) -> None:
        self.widget.cleanup()
        self.widget.close()
        self.widget.deleteLater()
        self._app.processEvents()
        self._tmp.cleanup()

    def test_editorial_deck_list_serif_header_container_and_i18n_parity(self) -> None:
        from PySide6.QtGui import QFont

        from mdnotes import i18n, theme
        from mdnotes.stats_widgets import EDITORIAL_SERIF_FAMILIES

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            self.widget.retranslate_ui()
            light_pal = theme.palette(theme.LIGHT)
            self.widget.setStyleSheet(theme.stylesheet(light_pal))
            self.widget.apply_theme(light_pal)

            # Container editorial centralizado (~980–1040px)
            self.assertGreaterEqual(self.widget._decks_container.maximumWidth(), 980)
            self.assertLessEqual(self.widget._decks_container.maximumWidth(), 1040)

            # Título "Flashcards" usa a mesma fonte serifada editorial do Calendar (34px, peso 400)
            for theme_name in (theme.LIGHT, theme.DARK):
                pal = theme.palette(theme_name)
                self.widget.setStyleSheet(theme.stylesheet(pal))
                self.widget.apply_theme(pal)
                self.widget.resize(1280, 720)
                self.widget.show()
                self._app.processEvents()

                title_font = self.widget.title_label.font()
                self.assertIn(title_font.family(), EDITORIAL_SERIF_FAMILIES)
                self.assertFalse(title_font.italic())
                self.assertEqual(title_font.weight(), QFont.Weight.Normal)
                self.assertGreaterEqual(title_font.pixelSize(), 32)
                self.assertLessEqual(title_font.pixelSize(), 36)
                self.assertEqual(self.widget.title_label.indent(), 0)
                self.assertEqual(self.widget.subtitle_label.indent(), 0)

                # Alinhamento à esquerda na mesma coluna (x) entre "Flashcards", subtítulo e "deck"
                container = self.widget._decks_container
                title_x = self.widget.title_label.mapTo(
                    container, self.widget.title_label.rect().topLeft()
                ).x()
                sub_x = self.widget.subtitle_label.mapTo(
                    container, self.widget.subtitle_label.rect().topLeft()
                ).x()
                table_x = self.widget.deck_table.mapTo(
                    container, self.widget.deck_table.rect().topLeft()
                ).x()
                self.assertEqual(title_x, sub_x)
                self.assertEqual(title_x, table_x)

            # Subtítulo dinâmico singular/plural em en e rodapé silencioso
            d1 = self.store.create_deck("Redes", now=self.now)
            self.store.create_card(d1.id, "Q1", "A1", now=self.now)
            self.widget.refresh(now=self.now)
            self.assertEqual(self.widget.subtitle_label.text(), "1 deck · 1 card · 1 due today")
            self.assertEqual(
                self.widget.footer_label.text(), "SM-2 spaced repetition · 100% offline"
            )

            d2 = self.store.create_deck("Lei 8112", now=self.now)
            self.store.create_card(d2.id, "Q2", "A2", now=self.now)
            self.widget.refresh(now=self.now)
            self.assertEqual(self.widget.subtitle_label.text(), "2 decks · 2 cards · 2 due today")

            # Paridade em pt_BR (singular/plural, cabeçalhos em caixa baixa, rodapé e alinhamento)
            i18n.set_language(i18n.LANG_PT_BR)
            self.widget.retranslate_ui()
            self.widget.refresh(now=self.now)
            self._app.processEvents()
            self.assertEqual(self.widget.subtitle_label.text(), "2 baralhos · 2 cards · 2 para hoje")
            self.assertEqual(
                self.widget.footer_label.text(), "Repetição espaçada SM-2 · 100% offline"
            )
            self.assertEqual(
                [
                    self.widget.deck_table.horizontalHeaderItem(c).text()
                    for c in range(6)
                ],
                ["baralho", "novos", "aprender", "revisar", "total", "ações"],
            )
            self.assertEqual(
                self.widget.title_label.mapTo(
                    self.widget._decks_container, self.widget.title_label.rect().topLeft()
                ).x(),
                self.widget.deck_table.mapTo(
                    self.widget._decks_container, self.widget.deck_table.rect().topLeft()
                ).x(),
            )
        finally:
            i18n.set_language(prev_lang)
            self.widget.retranslate_ui()

    def test_editorial_deck_microbar_empty_vs_mastered_states(self) -> None:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem

        from mdnotes import i18n, theme
        from mdnotes.flashcards.browser import DECK_META_ROLE, DeckRowMeta
        from mdnotes.stats_widgets import stats_colors

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            self.widget.retranslate_ui()
            pal = theme.palette(theme.LIGHT)
            self.widget.apply_theme(pal)
            sc = stats_colors(pal)

            # Baralho 0 ("A Vazio"): 0 cards -> trilha neutra vazia, nunca verde
            self.store.create_deck("A Vazio", now=self.now)

            # Baralho 1 ("B Novos"): 2 cards novos sem histórico -> trilha neutra vazia, nunca verde
            d_new = self.store.create_deck("B Novos", now=self.now)
            self.store.create_card(d_new.id, "Q1", "A1", now=self.now)
            self.store.create_card(d_new.id, "Q2", "A2", now=self.now)

            # Baralho 2 ("C Dominado"): 2 cards consolidados (>= 21 dias) -> barra verde-sálvia
            d_master = self.store.create_deck("C Dominado", now=self.now)
            for idx in range(2):
                self.store.create_card(
                    d_master.id,
                    f"MQ{idx}",
                    f"MA{idx}",
                    schedule=ScheduleState(
                        state=STATE_REVIEW,
                        interval=30.0,
                        repetitions=5,
                        due_at=self.now + timedelta(days=30),
                    ),
                    now=self.now,
                )

            self.widget.refresh(now=self.now)
            self._app.processEvents()

            meta_empty = self.widget.deck_table.item(0, 0).data(DECK_META_ROLE)
            meta_new = self.widget.deck_table.item(1, 0).data(DECK_META_ROLE)
            meta_master = self.widget.deck_table.item(2, 0).data(DECK_META_ROLE)
            self.assertIsInstance(meta_empty, DeckRowMeta)
            self.assertIsInstance(meta_new, DeckRowMeta)
            self.assertIsInstance(meta_master, DeckRowMeta)
            self.assertEqual(meta_empty.subtitle, "0 cards")
            self.assertEqual(meta_new.subtitle, "2 cards · 2 due now")
            self.assertEqual(meta_master.subtitle, "2 cards · 100% mastered")

            delegate = self.widget.deck_table.itemDelegate()
            model = self.widget.deck_table.model()

            def _has_color_in_bar(row: int, target: QColor) -> bool:
                img = QImage(360, 64, QImage.Format.Format_ARGB32)
                img.fill(QColor(pal.editor_bg))
                painter = QPainter(img)
                opt = QStyleOptionViewItem()
                opt.rect = QRect(0, 0, 360, 64)
                opt.widget = self.widget.deck_table
                delegate.paint(painter, opt, model.index(row, 0))
                painter.end()
                for y in range(44, 58):
                    for x in range(6, 155):
                        c = img.pixelColor(x, y)
                        if (
                            abs(c.red() - target.red()) <= 18
                            and abs(c.green() - target.green()) <= 18
                            and abs(c.blue() - target.blue()) <= 18
                        ):
                            return True
                return False

            # Baralho vazio e baralho apenas com cards novos NÃO exibem verde mastered
            self.assertFalse(_has_color_in_bar(0, sc.mastered_fill))
            self.assertFalse(_has_color_in_bar(1, sc.mastered_fill))
            # Baralho 100% dominado exibe a microbarra verde-sálvia
            self.assertTrue(_has_color_in_bar(2, sc.mastered_fill))
        finally:
            i18n.set_language(prev_lang)
            self.widget.retranslate_ui()

    def test_editorial_overflow_menus_row_study_and_responsive_viewports(self) -> None:
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QToolButton

        from mdnotes import i18n, theme

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            self.widget.retranslate_ui()
            dark_pal = theme.palette(theme.DARK)
            self.widget.setStyleSheet(theme.stylesheet(dark_pal))
            self.widget.apply_theme(dark_pal)

            # Baralho 0 ("Ativo"): 1 card due -> botão Study sólido (due="true")
            d_due = self.store.create_deck("Ativo", now=self.now)
            self.store.create_card(d_due.id, "Q1", "A1", now=self.now)

            # Baralho 1 ("Zerado"): 1 card no futuro -> botão Study ghost (due="false"), clicável -> free review
            d_zero = self.store.create_deck("Zerado", now=self.now)
            self.store.create_card(
                d_zero.id,
                "Q2",
                "A2",
                schedule=ScheduleState(
                    state=STATE_REVIEW,
                    interval=10.0,
                    repetitions=2,
                    due_at=self.now + timedelta(days=10),
                ),
                now=self.now,
            )
            self.widget.refresh(now=self.now)

            # 1) Menu "···" do cabeçalho agrupa exatamente as 5 ações esperadas
            hdr_labels = [
                act.text()
                for act in self.widget.header_more_menu.actions()
                if not act.isSeparator()
            ]
            self.assertEqual(
                hdr_labels,
                ["New deck", "Free review", "Import", "Export", "Statistics"],
            )

            # 2) Linha com due > 0 tem pílula sólida com ícone de play; linha zerada tem ghost clicável
            cell0 = self.widget.deck_table.cellWidget(0, 5)
            cell1 = self.widget.deck_table.cellWidget(1, 5)
            assert cell0 is not None and cell1 is not None
            btn0 = cell0.findChild(QPushButton, "FlashcardsStudyRowBtn")
            btn1 = cell1.findChild(QPushButton, "FlashcardsStudyRowBtn")
            more0 = cell0.findChild(QToolButton, "FlashcardsRowMoreBtn")
            assert btn0 is not None and btn1 is not None and more0 is not None

            self.assertEqual(btn0.property("due"), "true")
            self.assertFalse(btn0.icon().isNull())
            self.assertEqual(btn1.property("due"), "false")
            self.assertTrue(btn1.isEnabled())
            self.assertTrue(btn1.icon().isNull())

            # Clicar no Study ghost de linha zerada inicia revisão livre
            btn1.click()
            self.assertTrue(self.widget.is_cram_study)
            self.widget.show_decks()

            # 3) Menu "···" da linha contém as 4 ações (Manage cards, Export, Rename, Delete)
            row_menu = more0.menu()
            assert row_menu is not None
            row_actions = [act for act in row_menu.actions() if not act.isSeparator()]
            self.assertEqual(
                [act.text() for act in row_actions],
                ["Manage cards", "Export", "Rename", "Delete"],
            )

            # Ação Delete abre confirmação via overlay interno, sem QDialog
            row_actions[3].trigger()
            self._app.processEvents()
            self.assertTrue(self.widget.overlay.is_open)
            self.assertEqual(
                [w for w in QApplication.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()],
                [],
            )
            self.widget.overlay.dismiss()

            # 4) Sem clipping/quebra nos viewports 1280x720 e 1440x900 em en e pt_BR
            for lang in (i18n.LANG_EN, i18n.LANG_PT_BR):
                i18n.set_language(lang)
                self.widget.retranslate_ui()
                for w_px, h_px in ((1280, 720), (1440, 900)):
                    self.widget.resize(w_px, h_px)
                    self.widget.show()
                    self._app.processEvents()
                    self.assertLessEqual(self.widget._decks_container.width(), 1020)
                    for btn in (
                        self.widget.study_due_btn,
                        self.widget.new_card_btn,
                        self.widget.browse_cards_btn,
                        self.widget.header_more_btn,
                    ):
                        self.assertGreaterEqual(
                            btn.width(),
                            btn.sizeHint().width() - 1,
                            f"Clipped header button {btn.objectName()} at {w_px}x{h_px} ({lang})",
                        )
        finally:
            i18n.set_language(prev_lang)
            self.widget.retranslate_ui()


class EditorialStudyAndModalTests(unittest.TestCase):
    """Cobre o redesign editorial da tela de Estudo e do modal amplo 2 colunas Edit/New card."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name) / "ws"
        self.ws.mkdir()
        self.now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
        from PySide6.QtWidgets import QMainWindow

        from mdnotes.flashcards import FlashcardsWidget

        self.host = QMainWindow()
        self.host.resize(1280, 720)
        self.widget = FlashcardsWidget(workspace=self.ws, parent=self.host)
        self.host.setCentralWidget(self.widget)
        self.widget._study_now = self.now
        self.store = self.widget.store
        self.host.show()
        self._app.processEvents()

    def tearDown(self) -> None:
        self.widget.cleanup()
        self.host.close()
        self.host.deleteLater()
        self._app.processEvents()
        self._tmp.cleanup()

    def test_study_screen_serif_header_progress_bar_overflow_menu_and_themes(self) -> None:
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication, QDialog

        from mdnotes import i18n, theme
        from mdnotes.stats_widgets import EDITORIAL_SERIF_FAMILIES

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            self.widget.retranslate_ui()
            light_pal = theme.palette(theme.LIGHT)
            self.host.setStyleSheet(theme.stylesheet(light_pal))
            self.widget.apply_theme(light_pal)

            deck = self.store.create_deck("Estatuto da UFMS", now=self.now)
            self.store.create_card(deck.id, "Quais são as autonomias da UFMS?", "Didático-científica...", now=self.now)
            self.store.create_card(deck.id, "Segunda pergunta?", "Segunda resposta", now=self.now)
            self.widget.refresh(now=self.now)

            self.widget.start_study(deck.id, now=self.now)
            self._app.processEvents()

            # 1) Fonte serifada no título do baralho e na pergunta (seguro em Windows offscreen)
            deck_font = self.widget.study_deck_label.font()
            self.assertIn(deck_font.family(), EDITORIAL_SERIF_FAMILIES)
            self.assertFalse(deck_font.italic())
            self.assertEqual(deck_font.weight(), QFont.Weight.Normal)

            prompt_font = self.widget.front_label.font()
            self.assertIn(prompt_font.family(), EDITORIAL_SERIF_FAMILIES)
            self.assertFalse(prompt_font.italic())

            # 2) Contador remaining (plural -> singular) e microbarra de progresso avançam ao revisar
            self.assertEqual(self.widget.study_remaining_label.text(), "2 cards remaining")
            self.assertAlmostEqual(self.widget.study_progress_bar.progress_ratio, 0.0, places=3)
            self.assertEqual(self.widget.show_answer_text_label.text(), "Show answer")
            self.assertEqual(self.widget.show_answer_keycap_label.text(), "Space")

            # Minimapa oculto no zoom padrão 100%
            self.assertFalse(self.widget.scratchpad.minimap_toggle_btn.isVisible())

            # Avalia o primeiro card -> 1 card remaining e progresso em 50%
            self.widget.reveal_answer()
            self.assertIn("Again", self.widget.rate_buttons[Rating.AGAIN].text())
            self.assertIn("Easy", self.widget.rate_buttons[Rating.EASY].text())
            self.assertIn("4 days", self.widget.rate_buttons[Rating.EASY].text())
            for r_btn in self.widget.rate_buttons.values():
                btn_low = r_btn.text().casefold()
                self.assertNotIn("dia", btn_low)
                self.assertNotIn("dias", btn_low)
            self.widget.rate_current_card(Rating.EASY, now=self.now)
            self._app.processEvents()
            self.assertEqual(self.widget.study_remaining_label.text(), "1 card remaining")
            self.assertAlmostEqual(self.widget.study_progress_bar.progress_ratio, 0.5, places=3)

            # 3) Menu ··· expõe Delete card com confirmação in-window (zero QDialogs)
            self.assertTrue(self.widget.study_more_btn.isVisible())
            self.assertIn(self.widget.delete_card_action, self.widget.study_more_menu.actions())
            self.assertEqual(self.widget.delete_card_action.text(), "Delete card")
            self.widget.delete_card_action.trigger()
            self._app.processEvents()
            self.assertTrue(self.widget.overlay.is_open)
            self.assertEqual(self.widget.overlay.title_label.text(), "Delete card")
            self.assertEqual(
                [w for w in QApplication.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()],
                [],
            )
            self.widget.overlay.dismiss()

            # 4) Renderização nos 3 temas (Light, Dark, Blue) sem erros
            for tname in (theme.LIGHT, theme.DARK, theme.BLUE):
                pal = theme.palette(tname)
                qss = theme.stylesheet(pal)
                self.assertIn("QPushButton#FlashcardsPrimaryPillBtn", qss)
                self.assertIn("QLabel#FlashcardsStudyDeckTitle", qss)
                self.host.setStyleSheet(qss)
                self.widget.apply_theme(pal)
                self._app.processEvents()
                self.assertFalse(self.host.grab().isNull())
        finally:
            i18n.set_language(prev_lang)
            self.widget.retranslate_ui()

    def test_wide_two_column_edit_modal_geometry_swap_deck_chip_preview_and_no_pt_leak(self) -> None:
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QApplication

        from mdnotes import i18n, theme
        from mdnotes.stats_widgets import EDITORIAL_SERIF_FAMILIES

        prev_lang = i18n.get_language()
        try:
            i18n.set_language(i18n.LANG_EN)
            self.widget.retranslate_ui()
            light_pal = theme.palette(theme.LIGHT)
            self.host.setStyleSheet(theme.stylesheet(light_pal))
            self.widget.apply_theme(light_pal)

            d1 = self.store.create_deck("Estatuto da UFMS", now=self.now)
            d2 = self.store.create_deck("Redes", now=self.now)
            self.store.create_card(
                d1.id, "Quais são as autonomias?", "Autonomia didático-científica.", tags="ufms", now=self.now
            )
            self.widget.refresh(now=self.now)
            self.widget.start_study(d1.id, now=self.now)
            self.widget.prompt_edit_current_card()
            self._app.processEvents()

            ov = self.widget.overlay
            self.assertTrue(ov.is_open)

            # 1) Zero vazamento PT-BR no modo EN (título, chip, botões, rótulos, rodapé, tooltips)
            self.assertEqual(ov.title_label.text(), "Edit card")
            self.assertIn(ov.title_label.font().family(), EDITORIAL_SERIF_FAMILIES)
            self.assertEqual(ov.deck_combo.currentText(), "in Estatuto da UFMS")
            self.assertEqual(ov.edit_mode_btn.text(), "Edit")
            self.assertEqual(ov.preview_mode_btn.text(), "Preview")
            self.assertEqual(ov._front_col_label.text(), "FRONT (QUESTION)")
            self.assertEqual(ov._back_col_label.text(), "BACK")
            self.assertEqual(ov.front_add_image_btn.text(), "Image")
            self.assertEqual(ov.back_add_image_btn.text(), "Image")
            self.assertEqual(ov.swap_sides_btn.toolTip(), "Swap front & back")
            self.assertEqual(ov._tags_label.text(), "Tags:")
            self.assertEqual(ov.tags_edit.placeholderText(), "e.g. review, exam, chapter 2")
            self.assertEqual(ov.card_cancel_btn.text(), "Cancel")
            self.assertEqual(ov.card_save_btn.text(), "Save card")
            self.assertEqual(ov.card_hint_label.text(), "Ctrl+Enter Save · Ctrl+V Image · Esc Close")

            visible_en_texts = " ".join(
                [
                    ov.title_label.text(),
                    ov.deck_combo.currentText(),
                    ov.edit_mode_btn.text(),
                    ov.preview_mode_btn.text(),
                    ov._front_col_label.text(),
                    ov._back_col_label.text(),
                    ov.front_add_image_btn.text(),
                    ov.back_add_image_btn.text(),
                    ov.swap_sides_btn.toolTip(),
                    ov.tags_edit.placeholderText(),
                    ov.card_cancel_btn.text(),
                    ov.card_save_btn.text(),
                    ov.card_hint_label.text(),
                ]
            ).casefold()
            for pt_leak in ("editar", "baralho", "frente", "verso", "imagem", "inverter", "cancelar", "salvar"):
                self.assertNotIn(pt_leak, visible_en_texts)

            # 2) Dimensões responsivas e centralização exata em 1280x720 e 1440x900 sem clipping
            for w_px, h_px in ((1280, 720), (1440, 900)):
                self.host.resize(w_px, h_px)
                self._app.processEvents()
                pw = ov.panel.width()
                ph = ov.panel.height()
                self.assertGreaterEqual(pw, int(w_px * 0.75))
                self.assertLessEqual(pw, 1140)
                self.assertGreaterEqual(ph, int(h_px * 0.70))
                self.assertLessEqual(ph, h_px - 40)
                # Centralização horizontal e vertical do modal na largura/altura total do overlay
                overlay_center = ov.rect().center()
                panel_center = ov.panel.geometry().center()
                self.assertLessEqual(abs(panel_center.x() - overlay_center.x()), 2)
                self.assertLessEqual(abs(panel_center.y() - overlay_center.y()), 2)
                # Seletor Edit | Preview centralizado no mesmo eixo X do divisor central (⇄)
                toggle_cx = ov.card_mode_toggle_frame.mapTo(
                    ov.panel, ov.card_mode_toggle_frame.rect().center()
                ).x()
                swap_cx = ov.swap_sides_btn.mapTo(
                    ov.panel, ov.swap_sides_btn.rect().center()
                ).x()
                self.assertLessEqual(abs(toggle_cx - swap_cx), 2)
                # Colunas esquerda e direita lado a lado (2 colunas)
                self.assertLess(
                    ov.front_edit.mapTo(ov.panel, ov.front_edit.rect().topLeft()).x(),
                    ov.back_edit.mapTo(ov.panel, ov.back_edit.rect().topLeft()).x(),
                )

            # 3) Botão ⇄ inverte frente e verso e chip troca baralho sem truncar o texto
            ov.swap_sides_btn.click()
            self.assertEqual(ov.front_edit.toPlainText(), "Autonomia didático-científica.")
            self.assertEqual(ov.back_edit.toPlainText(), "Quais são as autonomias?")
            ov.swap_sides_btn.click()

            from PySide6.QtGui import QFontMetrics
            from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

            d2_idx = ov.deck_combo.findData(d2.id)
            self.assertGreaterEqual(d2_idx, 0)
            ov.deck_combo.setCurrentIndex(d2_idx)
            self._app.processEvents()
            self.assertEqual(ov.deck_combo.currentText(), "in Redes")
            self.assertLess(ov.deck_combo.width(), 150)
            opt = QStyleOptionComboBox()
            ov.deck_combo.initStyleOption(opt)
            edit_rect = ov.deck_combo.style().subControlRect(
                QStyle.ComplexControl.CC_ComboBox,
                opt,
                QStyle.SubControl.SC_ComboBoxEditField,
                ov.deck_combo,
            )
            text_w = QFontMetrics(ov.deck_combo.font()).horizontalAdvance("in Redes")
            self.assertGreaterEqual(edit_rect.width(), text_w)

            # 4) Edit | Preview via Ctrl+P preserva altura estável
            h_before = ov.panel.height()
            ctrl_p = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
            QApplication.sendEvent(ov.front_edit, ctrl_p)
            self._app.processEvents()
            self.assertTrue(ov.is_card_preview_mode)
            self.assertEqual(ov.panel.height(), h_before)

            # 5) Retranslate ao vivo para pt_BR atualiza título, chip, rótulos e rodapé
            i18n.set_language(i18n.LANG_PT_BR)
            self.widget.retranslate_ui()
            self._app.processEvents()
            self.assertEqual(ov.title_label.text(), "Editar card")
            self.assertEqual(ov.deck_combo.currentText(), "em Redes")
            self.assertEqual(ov.card_cancel_btn.text(), "Cancelar")
            self.assertEqual(ov.card_save_btn.text(), "Salvar card")
            self.assertEqual(ov.card_hint_label.text(), "Ctrl+Enter salvar · Ctrl+V imagem · Esc sair")

            ov.dismiss()
        finally:
            i18n.set_language(prev_lang)
            self.widget.retranslate_ui()


if __name__ == "__main__":
    unittest.main()



