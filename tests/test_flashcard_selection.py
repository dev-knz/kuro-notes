"""Testes do fluxo de criação de flashcard a partir da seleção no editor Markdown."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mdnotes import i18n, theme
from mdnotes.flashcard_io import split_selection_to_flashcard


class SplitSelectionHelperTests(unittest.TestCase):
    def test_explicit_double_colon_separator(self) -> None:
        self.assertEqual(
            split_selection_to_flashcard("Art. 37 :: LIMPE (princípios)"),
            ("Art. 37", "LIMPE (princípios)"),
        )

    def test_multiline_heading_or_question_splits_front_and_back(self) -> None:
        self.assertEqual(
            split_selection_to_flashcard("## Princípio da Legalidade\nSó faz o que a lei autoriza."),
            ("Princípio da Legalidade", "Só faz o que a lei autoriza."),
        )
        self.assertEqual(
            split_selection_to_flashcard("Qual o prazo do estágio probatório?\n3 anos."),
            ("Qual o prazo do estágio probatório?", "3 anos."),
        )

    def test_single_question_fills_front_and_excerpt_fills_back(self) -> None:
        self.assertEqual(
            split_selection_to_flashcard("O que é poder de polícia?"),
            ("O que é poder de polícia?", ""),
        )
        self.assertEqual(
            split_selection_to_flashcard("Definição sem ponto de interrogação"),
            ("", "Definição sem ponto de interrogação"),
        )
        self.assertEqual(split_selection_to_flashcard("   "), ("", ""))


class CreateFlashcardFromSelectionUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self._windows: list[object] = []

    def tearDown(self) -> None:
        for win in self._windows:
            if hasattr(win, "close"):
                win.close()
            if hasattr(win, "deleteLater"):
                win.deleteLater()
        self._app.processEvents()
        self._tmp.cleanup()

    def test_selection_modal_folder_match_swap_cancel_save_and_palette(self) -> None:
        from mdnotes.window import MainWindow

        subj_dir = self.root / "Lei8112"
        subj_dir.mkdir(parents=True)
        note_path = subj_dir / "Resumo.md"
        original_md = "# Lei 8112\n\nPrazo de posse :: 30 dias.\n"
        note_path.write_text(original_md, encoding="utf-8")

        win = MainWindow()
        self._windows.append(win)
        win.set_folder(self.root)
        win.show()
        self._app.processEvents()

        # Cria deck com nome case-insensitive correspondente à pasta de topo
        deck = win.flashcards_view.store.create_deck("lei8112")
        win.flashcards_view.store.create_deck("Outro")
        win.flashcards_view.refresh()

        win.open_note(note_path, focus=True)
        self._app.processEvents()

        # 1) Verifica comando registrado na Command Palette
        cmd_ids = {cmd.command_id for cmd in win._build_palette_commands()}
        self.assertIn("editor.create_flashcard", cmd_ids)

        # 2) Abre modal com seleção contendo `::` -> pré-preenche Front/Back, pasta->baralho e tag
        win.open_quick_flashcard_modal(
            pane=win.active_pane,
            selected_text="Prazo de posse :: 30 dias.",
        )
        self._app.processEvents()

        ov = win._modal_overlay
        self.assertTrue(ov.is_open)
        self.assertEqual(ov.deck_combo.currentData(), deck.id)
        self.assertEqual(ov.front_edit.toPlainText(), "Prazo de posse")
        self.assertEqual(ov.back_edit.toPlainText(), "30 dias.")
        self.assertEqual(ov.tags_edit.text().lower(), "lei8112")
        self.assertIn("[[Resumo]]", ov.link_source_checkbox.text())

        # 3) Botão Swap inverte Frente e Verso
        ov.swap_sides_btn.click()
        self._app.processEvents()
        self.assertEqual(ov.front_edit.toPlainText(), "30 dias.")
        self.assertEqual(ov.back_edit.toPlainText(), "Prazo de posse")

        # 4) Cancelar não altera decks nem o arquivo .md
        ov.dismiss()
        self._app.processEvents()
        self.assertEqual(win.flashcards_view.store.list_cards(deck_id=deck.id), [])
        self.assertEqual(note_path.read_text(encoding="utf-8"), original_md)

        # 5) Salvar incrementa New/Total sem modificar o arquivo .md
        win.open_quick_flashcard_modal(
            pane=win.active_pane,
            selected_text="Prazo de posse :: 30 dias.",
        )
        self._app.processEvents()
        self.assertTrue(ov.submit_card())
        self._app.processEvents()

        updated_deck = win.flashcards_view.store.get_deck(deck.id)
        assert updated_deck is not None
        self.assertEqual(updated_deck.new_count, 1)
        self.assertEqual(updated_deck.total_count, 1)
        self.assertEqual(note_path.read_text(encoding="utf-8"), original_md)

        # 6) Paridade i18n en / pt_BR e 3 temas
        for key in (
            "palette.cmd.create_flashcard",
            "flashcards.card.swap",
            "flashcards.card.swap_tooltip",
            "flashcards.card.saved_toast",
        ):
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            qss = theme.stylesheet(theme.palette(theme_name))
            self.assertIn("QPushButton#FlashcardsSwapBtn", qss)


if __name__ == "__main__":
    unittest.main()
