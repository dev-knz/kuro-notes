"""Testes unitários para a ponte Notas/PDF -> Flashcards, correspondência de baralho e backlinks."""

from __future__ import annotations

import gc
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QWidget

import mdnotes.window as window_mod
from mdnotes import storage
from mdnotes.flashcards import (
    DB_FILENAME,
    METADATA_DIR_NAME,
    Deck,
    FlashcardStore,
    FlashcardStoreError,
    suggest_deck_for_source,
    suggest_new_deck_name,
)
from mdnotes.pdf_engine import PdfDocumentCache
from mdnotes.window import TAB_FLASHCARDS, TAB_NOTES, MainWindow


class _BridgeStubEditor(QWidget):
    """Substituto leve de EditorView para testar fluxos de MainWindow sem WebEngine."""

    saveRequested = Signal(str, str)
    imagePasteRequested = Signal(str, str)
    noteLinkClicked = Signal(str)
    metaUpdated = Signal(dict)
    exportPdfRequested = Signal()
    exportHtmlRequested = Signal()
    createFlashcardRequested = Signal(str)
    ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._zoom = 1.0
        self._read_only = False
        self.loaded: list[tuple[Path, str, bool]] = []
        self.selected_text_value: str = ""

    def load_document(
        self,
        path: Path,
        markdown: str,
        focus: bool = False,
        preserve_scroll: bool = False,
    ) -> None:
        self.loaded.append((path, markdown, preserve_scroll))

    def show_empty(self, _message: str | None = None) -> None:
        pass

    def set_doc_id(self, _path: Path) -> None:
        pass

    def set_base_dir(self, _folder: Path | None) -> None:
        pass

    def set_theme(self, _name: str, _bg: str) -> None:
        pass

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = bool(read_only)

    @property
    def read_only(self) -> bool:
        return self._read_only

    def focus_editor(self) -> None:
        self.setFocus()

    def flush(self, callback) -> None:
        callback(None)

    def get_selected_text(self, callback) -> None:
        callback(self.selected_text_value)

    def find_in_page(self, _query: str, _backward: bool = False) -> None:
        pass

    def toggle_source_mode(self) -> None:
        pass

    def scroll_to_heading(self, _index: int) -> None:
        pass

    def setZoomFactor(self, factor: float) -> None:  # noqa: N802
        self._zoom = float(factor)

    def zoomFactor(self) -> float:  # noqa: N802
        return self._zoom

    def cleanup(self) -> None:
        pass


def _make_sample_pdf(pdf_path: Path, pages_text: list[str]) -> Path:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 120), text, fontsize=14)
    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


class DeckMatchingAndStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="tae-bridge-store-")).resolve()

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_suggest_deck_matches_folder_and_note_titles(self) -> None:
        decks = [
            Deck(id=1, name="Lei 8112", created_at=""),
            Deck(id=2, name="Redes", created_at=""),
            Deck(id=3, name="Estatuto da UFMS", created_at=""),
            Deck(id=4, name="Sistema Operacional", created_at=""),
            Deck(id=5, name="Português", created_at=""),
        ]

        cases = [
            ("lei8112/Lei nº 8.112-1990.md", "Lei 8112"),
            ("redes/camadas_osi.md", "Redes"),
            ("estatuto/artigos_principais.md", "Estatuto da UFMS"),
            ("sistema_operacional/escalonamento.md", "Sistema Operacional"),
            ("portugues/crase.md", "Português"),
            ("redes_tcp_ip.md", "Redes"),
        ]
        for rel_path, expected_name in cases:
            matched = suggest_deck_for_source(decks, rel_path)
            self.assertIsNotNone(matched, f"Nenhum baralho sugerido para {rel_path}")
            assert matched is not None
            self.assertEqual(matched.name, expected_name, f"Caminho: {rel_path}")

        self.assertIsNone(suggest_deck_for_source(decks, "receitas/bolo_de_cenoura.md"))

    def test_suggest_new_deck_name_humanizes_folder_or_stem(self) -> None:
        self.assertEqual(suggest_new_deck_name("lei8112/resumo.md"), "Lei 8112")
        self.assertEqual(
            suggest_new_deck_name("sistema_operacional/cap1.md"), "Sistema Operacional"
        )
        self.assertEqual(suggest_new_deck_name("redes_basicas.md"), "Redes Basicas")

    def test_store_migrates_legacy_db_and_persists_source_metadata(self) -> None:
        # Cria banco legado sem as colunas source_path / source_page
        db_dir = self.root / METADATA_DIR_NAME
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / DB_FILENAME
        conn = sqlite3.connect(str(db_path))
        conn.executescript(
            """
            CREATE TABLE decks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deck_id INTEGER NOT NULL,
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                front_image TEXT NOT NULL DEFAULT '',
                back_image TEXT NOT NULL DEFAULT '',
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
            INSERT INTO decks (id, name, created_at) VALUES (1, 'Lei 8112', '2026-01-01T00:00:00Z');
            INSERT INTO cards (deck_id, front, back, due_at, created_at, updated_at)
            VALUES (1, 'Antiga', 'Resposta antiga', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()
        conn.close()

        note_dir = self.root / "lei8112"
        note_dir.mkdir()
        note_file = note_dir / "Lei nº 8.112-1990.md"
        note_file.write_text("# Art. 1\n", encoding="utf-8")

        store = FlashcardStore(self.root)
        try:
            legacy = store.list_cards(1)[0]
            self.assertEqual(legacy.source_path, "")
            self.assertIsNone(legacy.source_page)

            created = store.create_card(
                1,
                "Qual o regime jurídico?",
                "Regime Jurídico Único",
                source_path="lei8112/Lei nº 8.112-1990.md",
                source_page=4,
            )
            self.assertEqual(created.source_path, "lei8112/Lei nº 8.112-1990.md")
            self.assertEqual(created.source_page, 4)
            self.assertEqual(store.resolve_source_path(created.source_path), note_file.resolve())
            self.assertIsNone(store.resolve_source_path("../fora_do_workspace.md"))

            # Rejeita path traversal ao criar
            with self.assertRaises(FlashcardStoreError):
                store.create_card(
                    1,
                    "Pergunta segura",
                    "Resposta segura",
                    source_path="../segredo.md",
                    source_page=2,
                )

            # Atualiza e migra caminho ao renomear nota/pasta
            updated = store.update_card(created.id, source_page=7)
            self.assertEqual(updated.source_page, 7)

            moved = store.relocate_source_paths(
                "lei8112/Lei nº 8.112-1990.md",
                "lei8112/Lei_8112_Atualizada.md",
            )
            self.assertEqual(moved, 1)
            reloaded = store.get_card(created.id)
            assert reloaded is not None
            self.assertEqual(reloaded.source_path, "lei8112/Lei_8112_Atualizada.md")
            self.assertEqual(reloaded.source_page, 7)

            moved_dir = store.relocate_source_paths("lei8112", "legislacao/lei8112", is_dir=True)
            self.assertEqual(moved_dir, 1)
            reloaded_dir = store.get_card(created.id)
            assert reloaded_dir is not None
            self.assertEqual(reloaded_dir.source_path, "legislacao/lei8112/Lei_8112_Atualizada.md")
        finally:
            store.close()


class PdfTextSelectionAndBridgeWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="tae-bridge-ui-")).resolve()
        self._settings_file = self.root / "test_settings.ini"
        self._windows: list[MainWindow] = []

    def tearDown(self) -> None:
        for win in self._windows:
            win.close()
            win.deleteLater()
        self._windows.clear()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self._app.processEvents()
        gc.collect()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_window(self) -> MainWindow:
        settings = QSettings(str(self._settings_file), QSettings.Format.IniFormat)
        with patch.object(window_mod, "EditorView", _BridgeStubEditor):
            win = MainWindow(settings=settings)
        win.resize(1200, 760)
        win.set_folder(self.root)
        self._windows.append(win)
        self._app.processEvents()
        return win

    def test_pdf_text_extraction_canvas_selection_and_context_menu(self) -> None:
        pdf_path = _make_sample_pdf(
            self.root / "manual.pdf",
            [
                "Pagina Um Introducao",
                "Pagina Dois Conceitos",
                "Pagina Tres Detalhes",
                "Regime Juridico Unico dos Servidores Publicos",
            ],
        )

        cache = PdfDocumentCache()
        try:
            text, rects = cache.extract_text_in_rect(pdf_path, 3, (0.05, 0.08, 0.95, 0.25))
            self.assertIn("Regime Juridico Unico", text)
            self.assertTrue(len(rects) >= 1)
        finally:
            cache.close_all()

        win = self._make_window()
        win.open_note(pdf_path, focus=True)
        self._app.processEvents()

        canvas = win.active_pane.drawing_view.canvas
        extracted = canvas.select_pdf_text_in_rect(3, (0.05, 0.08, 0.95, 0.25))
        self.assertIn("Regime Juridico Unico", extracted)
        self.assertEqual(canvas.selected_pdf_page_1based(), 4)

        menu = canvas._build_pdf_selection_context_menu()
        self.assertIsNotNone(menu)
        assert menu is not None
        labels = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertIn("Create flashcard from selection", labels)

        # Acionar a ação do menu de contexto abre o modal rápido com texto e página 4
        act = next(
            a for a in menu.actions() if a.text() == "Create flashcard from selection"
        )
        act.trigger()
        self._app.processEvents()

        self.assertTrue(win._modal_overlay.is_open)
        self.assertIn("Regime Juridico Unico", win._modal_overlay.back_edit.toPlainText())
        self.assertTrue(win._modal_overlay.link_source_checkbox.isChecked())
        self.assertIn("p. 4", win._modal_overlay.link_source_checkbox.text())

    def test_quick_modal_prefill_swap_inline_deck_and_counters_refresh(self) -> None:
        lei_dir = self.root / "lei8112"
        lei_dir.mkdir()
        note = lei_dir / "Lei nº 8.112-1990.md"
        storage.write_note(note, "# Lei 8.112\n\nArt. 1º Esta Lei institui o Regime Jurídico.\n")

        win = self._make_window()
        store = win.flashcards_view.store
        d_redes = store.create_deck("Redes")
        d_lei = store.create_deck("Lei 8112")
        store.create_deck("Estatuto da UFMS")
        store.create_deck("Sistema Operacional")
        win.flashcards_view.refresh()

        win.open_note(note, focus=True)
        self._app.processEvents()

        stub_editor = win.active_pane.editor
        assert isinstance(stub_editor, _BridgeStubEditor)
        stub_editor.selected_text_value = "Regime Jurídico dos Servidores Públicos Civis da União"
        loads_before = len(stub_editor.loaded)

        # Dispara pelo atalho Ctrl+Shift+F (com foco no editor)
        stub_editor.setFocus()
        win._on_create_flashcard_shortcut()
        self._app.processEvents()

        overlay = win._modal_overlay
        self.assertTrue(overlay.is_open)
        # Baralho correspondente à pasta lei8112 selecionado automaticamente
        self.assertEqual(overlay.deck_combo.currentData(), d_lei.id)
        # Texto selecionado pré-preenchido no Verso e checkbox de vínculo marcada
        self.assertEqual(overlay.front_edit.toPlainText(), "")
        self.assertEqual(
            overlay.back_edit.toPlainText(),
            "Regime Jurídico dos Servidores Públicos Civis da União",
        )
        self.assertTrue(overlay.link_source_checkbox.isChecked())
        self.assertIn("lei8112/Lei nº 8.112-1990", overlay.link_source_checkbox.text())

        # Testa botão ⇄ Inverter trocando texto e imagem entre Frente e Verso
        img = QImage(16, 16, QImage.Format.Format_RGB32)
        img.fill(QColor("#336699"))
        overlay.set_side_image("back", img)
        overlay.front_edit.setPlainText("O que institui a Lei 8.112/1990?")
        overlay.swap_card_sides()
        self.assertEqual(
            overlay.front_edit.toPlainText(),
            "Regime Jurídico dos Servidores Públicos Civis da União",
        )
        self.assertEqual(overlay.back_edit.toPlainText(), "O que institui a Lei 8.112/1990?")
        self.assertTrue(overlay.has_side_image("front"))
        self.assertFalse(overlay.has_side_image("back"))
        # Inverte de volta para salvar pergunta na Frente e resposta no Verso
        overlay.swap_card_sides()
        self.assertTrue(overlay.has_side_image("back"))

        # Salva o card e verifica que o documento continua aberto sem recarregar
        self.assertTrue(overlay.submit_card())
        self._app.processEvents()
        self.assertFalse(overlay.is_open)
        self.assertEqual(win.active_tab, TAB_NOTES)
        assert win.active_pane.current is not None
        self.assertEqual(win.active_pane.current.resolve(), note.resolve())
        self.assertEqual(len(stub_editor.loaded), loads_before)

        # Verifica persistência + atualização imediata dos contadores em Flashcards e Calendário
        cards = store.list_cards(d_lei.id)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].source_path, "lei8112/Lei nº 8.112-1990.md")
        self.assertIsNone(cards[0].source_page)
        self.assertTrue(cards[0].back_image)
        self.assertEqual(win.flashcards_view.study_due_btn.text(), "Study due (1)")
        self.assertEqual(win.calendar_view.day_reviews_badge.text(), "(1)")

        # Testa criação de baralho inline + desmarcar vínculo com a origem
        win.open_quick_flashcard_modal(selected_text="Camada de Transporte")
        self._app.processEvents()
        self.assertEqual(overlay.deck_combo.currentData(), d_lei.id)
        overlay._toggle_quick_deck_row(True)
        overlay.quick_deck_input.setText("Direito Administrativo")
        self.assertTrue(overlay.create_quick_deck())
        new_deck_id = int(overlay.deck_combo.currentData())
        self.assertNotIn(new_deck_id, (d_redes.id, d_lei.id))
        overlay.front_edit.setPlainText("Qual camada garante entrega confiável?")
        overlay.link_source_checkbox.setChecked(False)
        self.assertTrue(overlay.submit_card())

        unlinked = store.list_cards(new_deck_id)[0]
        self.assertEqual(unlinked.source_path, "")
        self.assertIsNone(unlinked.source_page)

    def test_study_backlink_opens_markdown_note_and_exact_pdf_page(self) -> None:
        lei_dir = self.root / "lei8112"
        lei_dir.mkdir()
        note_md = lei_dir / "Lei nº 8.112-1990.md"
        storage.write_note(note_md, "# Lei 8112\n")
        other_md = self.root / "outra.md"
        storage.write_note(other_md, "# Outra nota\n")
        pdf_file = _make_sample_pdf(
            lei_dir / "apostila.pdf",
            [
                "Capa da Apostila",
                "Capitulo 1",
                "Capitulo 2",
                "Artigo 13 Posse em trinta dias",
            ],
        )

        win = self._make_window()
        store = win.flashcards_view.store
        deck = store.create_deck("Lei 8112")
        c_md = store.create_card(
            deck.id,
            "Pergunta da nota MD",
            "Resposta MD",
            source_path="lei8112/Lei nº 8.112-1990.md",
        )
        c_pdf = store.create_card(
            deck.id,
            "Prazo para posse na Lei 8.112?",
            "30 dias contados da publicação do ato de provimento.",
            source_path="lei8112/apostila.pdf",
            source_page=4,
        )
        c_plain = store.create_card(deck.id, "Sem origem", "Resposta livre")

        # Abre outra nota primeiro para confirmar navegação de volta
        win.open_note(other_md, focus=True)
        self._app.processEvents()
        assert win.active_pane.current is not None
        self.assertEqual(win.active_pane.current.resolve(), other_md.resolve())

        # Estuda o baralho: primeiro card (c_md) mostra link para a nota Markdown
        win.open_flashcard_deck_study(deck.id)
        self._app.processEvents()
        self.assertEqual(win.active_tab, TAB_FLASHCARDS)
        self.assertEqual(win.flashcards_view.current_card.id, c_md.id)
        self.assertFalse(win.flashcards_view.source_link_btn.isHidden())
        self.assertEqual(
            win.flashcards_view.source_link_btn.text(),
            "Open source: lei8112/Lei nº 8.112-1990",
        )

        win.flashcards_view.source_link_btn.click()
        self._app.processEvents()
        self.assertEqual(win.active_tab, TAB_NOTES)
        assert win.active_pane.current is not None
        self.assertEqual(win.active_pane.current.resolve(), note_md.resolve())

        # Volta ao estudo, avalia c_md para avançar para c_pdf (página 4)
        win.set_active_tab(TAB_FLASHCARDS)
        self._app.processEvents()
        win.flashcards_view.reveal_answer()
        from mdnotes.flashcards import Rating

        win.flashcards_view.rate_current_card(Rating.EASY)
        self._app.processEvents()
        self.assertEqual(win.flashcards_view.current_card.id, c_pdf.id)
        self.assertFalse(win.flashcards_view.source_link_btn.isHidden())
        self.assertEqual(
            win.flashcards_view.source_link_btn.text(),
            "Open source: lei8112/apostila · p. 4",
        )

        # Salva previamente página 0 no QSettings para garantir que o jump para p. 4 vence a restauração
        win.active_pane.drawing_view.load_file(storage.ensure_pdf_notebook(pdf_file))
        win.active_pane.drawing_view.go_to_page(1)
        win.active_pane.drawing_view._view_state_armed = True
        win.active_pane.drawing_view._save_view_state()
        win.open_note(other_md)
        win.set_active_tab(TAB_FLASHCARDS)
        self._app.processEvents()

        # Clica no backlink do card de PDF e valida abertura na aba Notas + página 4!
        win.flashcards_view.source_link_btn.click()
        self._app.processEvents()
        self.assertEqual(win.active_tab, TAB_NOTES)
        assert win.active_pane.current is not None
        self.assertEqual(win.active_pane.current.resolve(), pdf_file.resolve())
        self.assertEqual(win.active_pane.drawing_view.canvas.current_page_index, 3)

        # Avança para c_plain (sem source_path) e confirma botão oculto
        win.set_active_tab(TAB_FLASHCARDS)
        win.flashcards_view.reveal_answer()
        win.flashcards_view.rate_current_card(Rating.EASY)
        self._app.processEvents()
        self.assertEqual(win.flashcards_view.current_card.id, c_plain.id)
        self.assertTrue(win.flashcards_view.source_link_btn.isHidden())

    def test_pane_header_button_and_rename_preserve_backlink(self) -> None:
        note = self.root / "redes.md"
        storage.write_note(note, "# Redes\n")

        win = self._make_window()
        deck = win.flashcards_view.store.create_deck("Redes")
        win.open_note(note, focus=True)
        win.open_split_view()
        self._app.processEvents()

        # Botão discreto "Criar card" no cabeçalho do painel em Split View
        self.assertFalse(win.left_pane.create_card_btn.isHidden())
        win.left_pane.create_card_btn.click()
        self._app.processEvents()
        self.assertTrue(win._modal_overlay.is_open)
        self.assertEqual(win._modal_overlay.deck_combo.currentData(), deck.id)
        win._modal_overlay.front_edit.setPlainText("O que é TCP?")
        win._modal_overlay.back_edit.setPlainText("Protocolo orientado a conexão.")
        self.assertTrue(win._modal_overlay.submit_card())

        card = win.flashcards_view.store.list_cards(deck.id)[0]
        self.assertEqual(card.source_path, "redes.md")

        # Renomear a nota atualiza o backlink no banco de flashcards
        win.rename_note(note, "redes_computadores")
        self._app.processEvents()
        reloaded = win.flashcards_view.store.get_card(card.id)
        assert reloaded is not None
        self.assertEqual(reloaded.source_path, "redes_computadores.md")


if __name__ == "__main__":
    unittest.main()
