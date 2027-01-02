"""Testes unitários para Copiar/Colar do laço via QClipboard e envio de recorte manuscrito para Flashcards."""

from __future__ import annotations

import gc
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QSettings, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QWidget

import mdnotes.window as window_mod
from mdnotes import i18n, storage
from mdnotes.drawing import STROKES_CLIPBOARD_MIME, TOOL_LASSO, DrawingView
from mdnotes.drawing_model import Stroke
from mdnotes.window import TAB_FLASHCARDS, TAB_NOTES, MainWindow


class _LightStubEditor(QWidget):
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

    def load_document(self, _path: Path, _md: str, focus: bool = False, preserve_scroll: bool = False) -> None:
        pass

    def show_empty(self, _msg: str | None = None) -> None:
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
        callback("")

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


class LassoClipboardAndFlashcardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        i18n.set_language(i18n.LANG_EN)
        self.root = Path(tempfile.mkdtemp(prefix="tae-lasso-")).resolve()
        self._settings_file = self.root / "test_settings.ini"
        self._views: list[DrawingView] = []
        self._windows: list[MainWindow] = []

    def tearDown(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.clear()
        for win in self._windows:
            win.close()
            win.deleteLater()
        self._windows.clear()
        for view in self._views:
            view.cleanup()
            view.close()
            view.deleteLater()
        self._views.clear()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self._app.processEvents()
        gc.collect()
        i18n.set_language(self._prev_lang)
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_drawing_view(self, path: Path) -> DrawingView:
        settings = QSettings(str(self._settings_file), QSettings.Format.IniFormat)
        view = DrawingView(settings=settings)
        view.resize(900, 700)
        view.set_workspace(self.root)
        view.load_file(path)
        self._views.append(view)
        self._app.processEvents()
        return view

    def _make_window(self) -> MainWindow:
        settings = QSettings(str(self._settings_file), QSettings.Format.IniFormat)
        with patch.object(window_mod, "EditorView", _LightStubEditor):
            win = MainWindow(settings=settings)
        win.resize(1200, 760)
        win.set_folder(self.root)
        self._windows.append(win)
        self._app.processEvents()
        return win

    @staticmethod
    def _select_rect_with_lasso(canvas, x0: float, y0: float, x1: float, y1: float) -> list[str]:
        canvas.set_tool(TOOL_LASSO)
        canvas.begin_lasso(QPointF(x0, y0))
        canvas.extend_lasso(QPointF(x1, y0))
        canvas.extend_lasso(QPointF(x1, y1))
        canvas.extend_lasso(QPointF(x0, y1))
        return canvas.end_lasso()

    def test_copy_lasso_to_clipboard_without_duplicating_and_paste_at_cursor_page_and_other_file(self) -> None:
        doc_a = storage.create_drawing(self.root, "CadernoA")
        doc_b = storage.create_drawing(self.root, "CadernoB")

        view = self._make_drawing_view(doc_a)
        canvas = view.canvas
        p1_id = canvas.page_id_at(0)

        s1 = Stroke(id="s1", color="blue", width=3.0, highlighter=False, points=[(100.0, 100.0, 0.8), (180.0, 140.0, 0.8)])
        s2 = Stroke(id="s2", color="red", width=2.5, highlighter=False, points=[(110.0, 150.0, 0.7), (170.0, 160.0, 0.7)])
        canvas.add_stroke(s1, page_id=p1_id)
        canvas.add_stroke(s2, page_id=p1_id)
        self.assertEqual(canvas.stroke_count, 2)

        # Seleciona traços com o laço e verifica botões separados de Copiar e Duplicar
        selected = self._select_rect_with_lasso(canvas, 80.0, 80.0, 210.0, 190.0)
        self.assertEqual(len(selected), 2)
        self.assertIn("Copy", view.selection_copy_btn.toolTip())
        self.assertIn("Duplicate", view.selection_duplicate_btn.toolTip())

        # Menu de contexto do laço contém ações distintas de Copiar, Duplicar e Criar flashcard
        menu = canvas._build_lasso_selection_context_menu()
        self.assertIsNotNone(menu)
        assert menu is not None
        labels = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertIn("Copy", labels)
        self.assertIn("Duplicate", labels)
        self.assertIn("Create flashcard from selection", labels)
        self.assertIn("Delete", labels)

        # Ctrl+C copia para o clipboard SEM duplicar imediatamente na tela
        self.assertTrue(view.copy_selected_strokes())
        self.assertEqual(canvas.stroke_count, 2)

        clipboard = QApplication.clipboard()
        assert clipboard is not None
        mime = clipboard.mimeData()
        self.assertIsNotNone(mime)
        assert mime is not None
        self.assertTrue(mime.hasFormat(STROKES_CLIPBOARD_MIME))
        self.assertEqual(STROKES_CLIPBOARD_MIME, "application/x-taedraw-strokes")
        self.assertTrue(mime.hasFormat("image/png"))
        self.assertTrue(mime.hasImage())
        clip_img = clipboard.image()
        self.assertFalse(clip_img.isNull())
        self.assertGreater(clip_img.width(), 20)
        self.assertGreater(clip_img.height(), 20)
        # Fundo transparente no canto (0, 0) da imagem copiada
        self.assertEqual(clip_img.pixelColor(0, 0).alpha(), 0)

        # Ctrl+V centralizado na posição informada do cursor na mesma página
        target = QPointF(420.0, 360.0)
        self.assertTrue(view.paste_from_clipboard(target_scene_pos=target))
        self.assertEqual(canvas.stroke_count, 4)
        self.assertEqual(len(canvas.selected_stroke_ids), 2)
        pasted_pts = [pt for st in canvas.selected_strokes() for pt in st.points]
        cx = 0.5 * (min(p[0] for p in pasted_pts) + max(p[0] for p in pasted_pts))
        cy = 0.5 * (min(p[1] for p in pasted_pts) + max(p[1] for p in pasted_pts))
        self.assertAlmostEqual(cx, target.x(), delta=2.0)
        self.assertAlmostEqual(cy, target.y(), delta=2.0)

        # Cola em uma nova página (página 2)
        page2 = view.insert_blank_page_after_current()
        assert page2 is not None
        canvas.scroll_to_page(1)
        self.assertTrue(view.paste_from_clipboard())
        self.assertEqual(canvas.stroke_count, 6)
        self.assertEqual(canvas.selection_page_id, page2.page_id)

        # Troca para outro arquivo .taedraw e cola com Ctrl+V (viewport atual)
        view.load_file(doc_b)
        self.assertEqual(canvas.stroke_count, 0)
        self.assertTrue(view.paste_from_clipboard())
        self.assertEqual(canvas.stroke_count, 2)
        self.assertEqual(len(canvas.selected_stroke_ids), 2)

        # Clipboard contendo apenas uma imagem comum continua colando como DrawingImage
        plain_img = QImage(32, 24, QImage.Format.Format_ARGB32)
        plain_img.fill(QColor("#228833"))
        clipboard.setImage(plain_img)
        self.assertTrue(view.paste_from_clipboard())
        self.assertEqual(canvas.image_count, 1)

    def test_ctrl_shift_f_and_context_menu_send_lasso_crop_to_flashcards(self) -> None:
        redes_dir = self.root / "redes"
        redes_dir.mkdir()
        drawing_path = storage.create_drawing(redes_dir, "Diagrama_TCP")

        win = self._make_window()
        store = win.flashcards_view.store
        deck_redes = store.create_deck("Redes")
        store.create_deck("Lei 8112")
        win.flashcards_view.refresh()

        win.open_note(drawing_path, focus=True)
        self._app.processEvents()

        dview = win.active_pane.drawing_view
        canvas = dview.canvas
        # Adiciona segunda página e desenha traços na página 2
        page2 = dview.insert_blank_page_after_current()
        assert page2 is not None
        canvas.scroll_to_page(1)
        p2_item = canvas._pages[1]
        p2_top = p2_item.pos().y()

        st = Stroke(
            id="tcp1",
            color="blue",
            width=4.0,
            highlighter=False,
            points=[(120.0, 120.0, 0.9), (260.0, 120.0, 0.9), (260.0, 210.0, 0.9)],
        )
        canvas.add_stroke(st, page_id=page2.page_id)
        self.assertTrue(dview.flush())

        # Seleciona o traço na página 2 com o laço
        selected = self._select_rect_with_lasso(
            canvas, 90.0, p2_top + 90.0, 290.0, p2_top + 240.0
        )
        self.assertEqual(selected, ["tcp1"])

        # Aciona Ctrl+Shift+F com foco no canvas
        canvas.setFocus()
        win._on_create_flashcard_shortcut()
        self._app.processEvents()

        overlay = win._modal_overlay
        self.assertTrue(overlay.is_open)
        # Baralho "Redes" auto-selecionado pela pasta redes/
        self.assertEqual(overlay.deck_combo.currentData(), deck_redes.id)
        # Recorte manuscrito pré-preenchido no Verso
        self.assertTrue(overlay.has_side_image("back"))
        self.assertFalse(overlay.has_side_image("front"))
        self.assertTrue(overlay.link_source_checkbox.isChecked())
        self.assertIn("redes/Diagrama_TCP", overlay.link_source_checkbox.text())
        self.assertIn("p. 2", overlay.link_source_checkbox.text())

        # Botão ⇄ Inverter troca imagem e texto entre Frente e Verso
        overlay.front_edit.setPlainText("Desenhe o 3-way handshake do TCP")
        overlay.swap_card_sides()
        self.assertTrue(overlay.has_side_image("front"))
        self.assertFalse(overlay.has_side_image("back"))
        self.assertEqual(overlay.back_edit.toPlainText(), "Desenhe o 3-way handshake do TCP")
        # Inverte de volta para salvar pergunta na Frente e recorte manuscrito no Verso
        overlay.swap_card_sides()
        self.assertTrue(overlay.has_side_image("back"))
        self.assertEqual(overlay.front_edit.toPlainText(), "Desenhe o 3-way handshake do TCP")

        # Salva o card e valida persistência da imagem + source_path + source_page
        self.assertTrue(overlay.submit_card())
        self._app.processEvents()
        self.assertFalse(overlay.is_open)

        cards = store.list_cards(deck_redes.id)
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card.source_path, "redes/Diagrama_TCP.taedraw")
        self.assertEqual(card.source_page, 2)
        self.assertTrue(card.back_image)
        media_file = store.resolve_media_path(card.back_image)
        self.assertIsNotNone(media_file)
        assert media_file is not None
        self.assertTrue(media_file.is_file())

        # Também valida o acionamento pelo menu de contexto do laço ("Criar flashcard da seleção")
        menu = canvas._build_lasso_selection_context_menu()
        self.assertIsNotNone(menu)
        assert menu is not None
        act_card = next(
            a for a in menu.actions() if a.text() == "Create flashcard from selection"
        )
        act_card.trigger()
        self._app.processEvents()
        self.assertTrue(overlay.is_open)
        self.assertTrue(overlay.has_side_image("back"))
        overlay.dismiss()

        # Na revisão do flashcard, clicar no backlink abre o .taedraw direto na página 2
        other_note = self.root / "outra.md"
        storage.write_note(other_note, "# Outra\n")
        win.open_note(other_note)
        win.open_flashcard_deck_study(deck_redes.id)
        self._app.processEvents()
        self.assertEqual(win.active_tab, TAB_FLASHCARDS)
        self.assertEqual(
            win.flashcards_view.source_link_btn.text(),
            i18n.tr(
                "flashcards.study.source_open_page",
                source="redes/Diagrama_TCP",
                page=2,
            ),
        )
        win.flashcards_view.source_link_btn.click()
        self._app.processEvents()
        self.assertEqual(win.active_tab, TAB_NOTES)
        assert win.active_pane.current is not None
        self.assertEqual(win.active_pane.current.resolve(), drawing_path.resolve())
        self.assertEqual(win.active_pane.drawing_view.canvas.current_page_index, 1)


if __name__ == "__main__":
    unittest.main()
