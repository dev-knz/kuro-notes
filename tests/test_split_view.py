"""Testes automatizados para o modo de Tela Dividida (Split View) lado a lado."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSettings, Qt, Signal
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import QApplication, QSplitter, QWidget

from mdnotes import storage
from mdnotes import window as window_mod
from mdnotes.drawing_model import loads_document


class _StatefulStubEditor(QWidget):
    """Editor Markdown simulado com estado independente por painel para testes determinísticos."""

    saveRequested = Signal(str, str)
    imagePasteRequested = Signal(str, str)
    noteLinkClicked = Signal(str)
    metaUpdated = Signal(dict)
    exportPdfRequested = Signal()
    exportHtmlRequested = Signal()
    ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.doc_id: str | None = None
        self.markdown: str = ""
        self.dirty: bool = False
        self.read_only: bool = False
        self.load_history: list[tuple[Path, str, bool, bool]] = []
        self._zoom: float = 1.0
        self.base_dir: Path | None = None
        self.theme: str = "light"
        self.focused: bool = False
        self.empty_shown: bool = False
        self.cleaned_up: bool = False

    def set_theme(self, name: str, _bg: str) -> None:
        self.theme = name

    def set_read_only(self, read_only: bool) -> None:
        self.read_only = bool(read_only)
        if self.read_only:
            self.dirty = False

    def setZoomFactor(self, zoom: float) -> None:
        self._zoom = float(zoom)

    def zoomFactor(self) -> float:
        return self._zoom

    def set_base_dir(self, folder: Path | None) -> None:
        self.base_dir = folder

    def set_doc_id(self, path: Path) -> None:
        self.doc_id = str(path)

    def focus_editor(self) -> None:
        self.focused = True
        self.setFocus()

    def load_document(
        self,
        path: Path,
        markdown: str,
        focus: bool = False,
        preserve_scroll: bool = False,
    ) -> None:
        self.doc_id = str(path)
        self.markdown = markdown
        self.dirty = False
        self.empty_shown = False
        self.load_history.append((path, markdown, focus, preserve_scroll))
        words = len(markdown.split())
        self.metaUpdated.emit(
            {"dirty": False, "sourceMode": False, "headings": [], "words": words, "chars": len(markdown)}
        )

    def show_empty(self, _message: str | None = None) -> None:
        self.doc_id = None
        self.markdown = ""
        self.dirty = False
        self.empty_shown = True

    def find_in_page(self, _query: str, backward: bool = False) -> None:
        pass

    def toggle_source_mode(self) -> None:
        pass

    def scroll_to_heading(self, _idx: int) -> None:
        pass

    def insert_image(self, _src: str, _alt: str = "") -> None:
        pass

    def simulate_edit(self, new_markdown: str, *, auto_save: bool = False) -> None:
        """Simula edição no buffer deste painel (com ou sem disparo de auto-save)."""
        if self.read_only:
            return
        self.markdown = new_markdown
        self.dirty = not auto_save
        words = len(new_markdown.split())
        self.metaUpdated.emit(
            {
                "dirty": self.dirty,
                "sourceMode": False,
                "headings": [],
                "words": words,
                "chars": len(new_markdown),
            }
        )
        if auto_save and self.doc_id is not None:
            self.saveRequested.emit(self.doc_id, new_markdown)

    def flush(self, callback) -> None:
        if self.read_only:
            callback(None)
            return
        if self.dirty and self.doc_id is not None:
            self.dirty = False
            callback({"id": self.doc_id, "markdown": self.markdown})
        else:
            callback(None)

    def cleanup(self) -> None:
        self.cleaned_up = True


def _draw_stroke(drawing_view, y: float = 120.0) -> None:
    c = drawing_view.canvas
    c.begin_stroke(QPointF(100.0, y), 0.6)
    c.extend_stroke(QPointF(240.0, y + 20.0), 0.6)
    c.end_stroke()


class SplitViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="tae-split-")).resolve()
        self.workspace = self.root / "ws"
        self.workspace.mkdir()
        self._windows: list[window_mod.MainWindow] = []

    def tearDown(self) -> None:
        for win in self._windows:
            try:
                win._closing = True
                app = QApplication.instance()
                if app is not None:
                    try:
                        app.focusChanged.disconnect(win._on_app_focus_changed)
                    except (RuntimeError, TypeError):
                        pass
                win._settings_overlay.cleanup()
                for pane in win._panes():
                    pane.cleanup()
                win.flashcards_view.cleanup()
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass
        self._app.processEvents()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_window(self, ini_name: str = "split.ini") -> window_mod.MainWindow:
        settings = QSettings(str(self.root / ini_name), QSettings.Format.IniFormat)
        with mock.patch.object(window_mod, "EditorView", _StatefulStubEditor):
            win = window_mod.MainWindow(settings=settings)
        self._windows.append(win)
        win.resize(1280, 760)
        win.show()
        self._app.processEvents()
        return win

    def _find_shortcut(self, win: window_mod.MainWindow, key_str: str) -> QShortcut | None:
        for sc in win.findChildren(QShortcut):
            if sc.key().toString() == key_str:
                return sc
        return None

    def _wait_until(self, predicate, *, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        self._app.processEvents()
        return bool(predicate())

    def test_initial_state_single_pane_and_ctrl_backslash_shortcut(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        storage.write_note(nota_a, "# Nota A")

        win = self._make_window()
        win.set_folder(self.workspace)
        self._app.processEvents()

        self.assertIsInstance(win.workspace_splitter, QSplitter)
        self.assertEqual(win.workspace_splitter.orientation(), Qt.Orientation.Horizontal)
        self.assertFalse(win.is_split_open)
        self.assertTrue(win.right_pane.isHidden())
        self.assertFalse(win.right_pane.is_initialized)
        self.assertIs(win.active_pane, win.left_pane)
        self.assertFalse(win.left_pane.property("splitOpen"))
        self.assertTrue(win.left_pane.header.isHidden())
        self.assertIs(win.left_pane.tab_bar.parent(), win.inline_tab_host)
        self.assertTrue(win.left_pane.header_stats.isHidden())
        self.assertFalse(win.split_btn.isChecked())

        sc_split = self._find_shortcut(win, "Ctrl+\\")
        self.assertIsNotNone(sc_split)
        sc_sidebar = self._find_shortcut(win, "Ctrl+Shift+B")
        self.assertIsNotNone(sc_sidebar)

    def test_ctrl_backslash_toggles_split_view_and_duplicates_current_document(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        storage.write_note(nota_a, "# Conteúdo de A")

        win = self._make_window()
        win.set_folder(self.workspace)
        self._app.processEvents()

        sc_split = self._find_shortcut(win, "Ctrl+\\")
        assert sc_split is not None

        # Abre via Ctrl+\: duplica NotaA no painel direito e ativa foco no painel direito
        sc_split.activated.emit()
        self._app.processEvents()

        self.assertTrue(win.is_split_open)
        self.assertFalse(win.right_pane.isHidden())
        self.assertTrue(win.split_btn.isChecked())
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())
        self.assertEqual(win.right_pane.current.resolve(), nota_a.resolve())
        self.assertIs(win.active_pane, win.right_pane)
        self.assertTrue(win.right_pane.property("splitOpen"))
        self.assertTrue(win.left_pane.property("splitOpen"))
        self.assertTrue(win.right_pane.property("active"))
        self.assertFalse(win.left_pane.property("active"))
        self.assertFalse(win.left_pane.header.isHidden())
        self.assertFalse(win.right_pane.header.isHidden())
        self.assertIsNotNone(win.right_pane.close_btn)

        # Verifica divisão 50% / 50%
        sizes = win.workspace_splitter.sizes()
        self.assertEqual(len(sizes), 2)
        self.assertGreater(sizes[0], 0)
        self.assertGreater(sizes[1], 0)
        self.assertLessEqual(abs(sizes[0] - sizes[1]), 4)

        # Pressionar Ctrl+\ novamente fecha o painel direito e restaura 100% para o esquerdo
        sc_split.activated.emit()
        self._app.processEvents()

        self.assertFalse(win.is_split_open)
        self.assertTrue(win.right_pane.isHidden())
        self.assertFalse(win.split_btn.isChecked())
        self.assertIs(win.active_pane, win.left_pane)
        self.assertTrue(win.left_pane.property("active"))
        self.assertFalse(win.left_pane.property("splitOpen"))
        self.assertTrue(win.left_pane.header.isHidden())
        self.assertIs(win.left_pane.tab_bar.parent(), win.inline_tab_host)
        self.assertTrue(win.left_pane.header_stats.isHidden())
        self.assertEqual(win.workspace_splitter.sizes()[1], 0)

    def test_sidebar_context_menu_open_to_side_opens_right_pane_50_50(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        sub = storage.create_subfolder(self.workspace, "Pasta")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        self._app.processEvents()

        # Menu de contexto em pasta NÃO deve oferecer "Abrir ao lado"
        sub_item = win.sidebar._item_for(sub.resolve())
        self.assertIsNotNone(sub_item)
        sub_rect = win.sidebar.tree.visualItemRect(sub_item)
        sub_menu = win.sidebar._build_context_menu(sub_rect.center())
        self.assertNotIn("Open to the side", [a.text() for a in sub_menu.actions()])

        # Menu de contexto em arquivo oferece "Open to the side" e abre NotaB no painel direito
        item_b = win.sidebar._item_for(nota_b.resolve())
        self.assertIsNotNone(item_b)
        rect_b = win.sidebar.tree.visualItemRect(item_b)
        menu_b = win.sidebar._build_context_menu(rect_b.center())
        open_side_action = next(
            (a for a in menu_b.actions() if a.text() == "Open to the side"),
            None,
        )
        self.assertIsNotNone(open_side_action)
        assert open_side_action is not None
        open_side_action.trigger()
        self._app.processEvents()

        self.assertTrue(win.is_split_open)
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())
        self.assertEqual(win.right_pane.current.resolve(), nota_b.resolve())
        self.assertIs(win.active_pane, win.right_pane)
        sizes = win.workspace_splitter.sizes()
        self.assertGreater(sizes[0], 0)
        self.assertGreater(sizes[1], 0)
        self.assertLessEqual(abs(sizes[0] - sizes[1]), 4)

    def test_switching_focus_between_panes_routes_sidebar_activation(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        nota_c = storage.create_note(self.workspace, "NotaC")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")
        storage.write_note(nota_c, "# C")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note_to_side(nota_b)
        self._app.processEvents()

        # Painel direito está focado -> clicar em NotaC na barra lateral abre no painel direito
        self.assertIs(win.active_pane, win.right_pane)
        win.sidebar.noteActivated.emit(nota_c)
        self._app.processEvents()
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())
        self.assertEqual(win.right_pane.current.resolve(), nota_c.resolve())

        # Alterna foco para o painel esquerdo -> indicador visual e título acompanham
        win.left_pane.activated.emit(win.left_pane)
        self._app.processEvents()
        self.assertIs(win.active_pane, win.left_pane)
        self.assertTrue(win.left_pane.property("active"))
        self.assertFalse(win.right_pane.property("active"))
        self.assertEqual(win.title_label.text(), "NotaA")

        # Clicar em NotaB na barra lateral agora abre no painel esquerdo sem afetar o direito
        win.sidebar.noteActivated.emit(nota_b)
        self._app.processEvents()
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_b.resolve())
        self.assertEqual(win.right_pane.current.resolve(), nota_c.resolve())

    def test_independent_editing_saving_and_zoom_for_notes_drawings_and_pdf(self) -> None:
        import pymupdf

        nota_a = storage.create_note(self.workspace, "NotaA")
        storage.write_note(nota_a, "# Nota A original")
        draw_b = storage.create_drawing(self.workspace, "EsbocoB")
        pdf_c = self.workspace / "Apostila.pdf"
        doc = pymupdf.open()
        doc.new_page(width=595, height=842)
        doc.new_page(width=595, height=842)
        doc.save(str(pdf_c))
        doc.close()

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note_to_side(draw_b)
        self._app.processEvents()

        # Painel esquerdo exibe Markdown e painel direito exibe canvas de desenho
        self.assertTrue(win.is_split_open)
        self.assertFalse(win.left_pane.is_drawing())
        self.assertTrue(win.right_pane.is_drawing())
        self.assertFalse(win.left_pane.read_only)
        self.assertFalse(win.right_pane.read_only)

        # Edita ambos independentemente
        win.left_pane.editor.simulate_edit("# Nota A editada", auto_save=False)
        _draw_stroke(win.right_pane.drawing_view, 140.0)
        self.assertTrue(win.left_pane.editor.dirty)
        self.assertTrue(win.right_pane.drawing_view.is_dirty)

        # Salva ambos de forma atômica e aguarda de forma determinística a persistência em disco
        win.save_now()
        win.right_pane.drawing_view.wait_for_async_saves(5000)
        self._wait_until(
            lambda: storage.read_note(nota_a) == "# Nota A editada"
            and not win.right_pane.drawing_view.is_dirty,
            timeout=5.0,
        )

        self.assertEqual(
            storage.read_note(nota_a),
            "# Nota A editada",
            msg=f"statusBar={win.statusBar().currentMessage()!r}",
        )
        saved_draw = loads_document(storage.read_note(draw_b))
        self.assertEqual(len(saved_draw.pages[0].strokes), 1)

        # Abre PDF no painel direito ao lado da nota Markdown no painel esquerdo
        win.set_active_pane(win.right_pane)
        win.open_note(pdf_c)
        self._app.processEvents()
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())
        self.assertEqual(win.right_pane.current.resolve(), pdf_c.resolve())
        self.assertTrue(win.right_pane.is_drawing())
        self.assertEqual(win.right_pane.drawing_view.canvas.page_count, 2)

        # Zoom independente por painel (esquerdo Markdown vs direito PDF)
        win.set_active_pane(win.left_pane)
        left_zoom_before = win.left_pane.zoom_factor
        right_scale_before = win.right_pane.drawing_view.canvas.scale_factor
        win._zoom(+0.2)
        self.assertGreater(win.left_pane.zoom_factor, left_zoom_before)
        self.assertAlmostEqual(
            win.right_pane.drawing_view.canvas.scale_factor, right_scale_before, places=4
        )

        win.set_active_pane(win.right_pane)
        win._zoom(+0.2)
        self.assertGreater(win.right_pane.drawing_view.canvas.scale_factor, right_scale_before)
        self.assertGreater(win.left_pane.zoom_factor, left_zoom_before)

    def test_same_markdown_file_opens_second_pane_read_only_with_passive_sync(self) -> None:
        shared = storage.create_note(self.workspace, "Compartilhada")
        storage.write_note(shared, "# Versão 1")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(shared)
        win.open_split_view()  # duplica Compartilhada no painel direito
        self._app.processEvents()

        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), shared.resolve())
        self.assertEqual(win.right_pane.current.resolve(), shared.resolve())
        # Painel original (esquerdo) permanece editável; duplicado (direito) fica em somente leitura
        self.assertFalse(win.left_pane.read_only)
        self.assertTrue(win.left_pane.read_only_badge.isHidden())
        self.assertFalse(win.left_pane.editor.read_only)
        self.assertTrue(win.right_pane.read_only)
        self.assertFalse(win.right_pane.read_only_badge.isHidden())
        self.assertEqual(win.right_pane.read_only_badge.text(), "Somente leitura")
        self.assertTrue(win.right_pane.editor.read_only)

        # Tentativa forçada de salvamento vinda do painel somente leitura é ignorada
        win.right_pane.editor.saveRequested.emit(str(shared), "# Tentativa indevida")
        win._write(shared, "# Tentativa direta", source_pane=win.right_pane)
        self.assertEqual(storage.read_note(shared), "# Versão 1")

        # Edita e salva rapidamente 2x no painel esquerdo -> debounce agrupa em 1 reload passivo
        win.set_active_pane(win.left_pane)
        win.left_pane.editor.focus_editor()
        loads_before = len(win.right_pane.editor.load_history)
        with mock.patch.object(storage, "write_note", wraps=storage.write_note) as spy_write:
            win.left_pane.editor.simulate_edit("# Versão 2A", auto_save=True)
            win.left_pane.editor.simulate_edit("# Versão 2B final", auto_save=True)
            self.assertTrue(win._passive_sync_timer.isActive())
            self.assertEqual(spy_write.call_count, 2)

            # Dispara o debounce da atualização passiva
            win._flush_passive_sync()
            self._app.processEvents()

            # Apenas 1 reload passivo no painel direito, sem novos writes (zero loop) e sem roubar foco
            self.assertEqual(spy_write.call_count, 2)
            self.assertEqual(len(win.right_pane.editor.load_history), loads_before + 1)
            last_load = win.right_pane.editor.load_history[-1]
            self.assertEqual(last_load[1], "# Versão 2B final")
            self.assertFalse(last_load[2])  # focus=False
            self.assertTrue(last_load[3])   # preserve_scroll=True
            self.assertIs(win.active_pane, win.left_pane)
            self.assertFalse(win.right_pane.editor.dirty)

        self.assertEqual(storage.read_note(shared), "# Versão 2B final")

        # Fechar o painel direito somente leitura não regrava o arquivo nem perde alterações
        win.close_split_view()
        self._app.processEvents()
        self.assertEqual(storage.read_note(shared), "# Versão 2B final")
        self.assertFalse(win.left_pane.read_only)

    def test_same_drawing_file_opens_second_pane_read_only_without_save_loop(self) -> None:
        shared_draw = storage.create_drawing(self.workspace, "QuadroComum")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(shared_draw)
        win.open_split_view()
        self._app.processEvents()

        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), shared_draw.resolve())
        self.assertEqual(win.right_pane.current.resolve(), shared_draw.resolve())

        # Painel esquerdo editável; painel direito somente leitura com ferramentas de desenho desabilitadas
        self.assertFalse(win.left_pane.read_only)
        self.assertFalse(win.left_pane.drawing_view.read_only)
        self.assertTrue(win.left_pane.drawing_view.pen_btn.isEnabled())

        self.assertTrue(win.right_pane.read_only)
        self.assertFalse(win.right_pane.read_only_badge.isHidden())
        self.assertTrue(win.right_pane.drawing_view.read_only)
        self.assertTrue(win.right_pane.drawing_view.canvas.read_only)
        self.assertFalse(win.right_pane.drawing_view.pen_btn.isEnabled())
        self.assertFalse(win.right_pane.drawing_view.eraser_btn.isEnabled())
        self.assertFalse(win.right_pane.drawing_view.lasso_btn.isEnabled())
        self.assertFalse(win.right_pane.drawing_view.image_btn.isEnabled())
        self.assertFalse(win.right_pane.drawing_view.add_page_btn.isEnabled())
        self.assertFalse(win.right_pane.drawing_view.bg_btn.isEnabled())
        # Controles de leitura/navegação continuam disponíveis
        self.assertTrue(win.right_pane.drawing_view.hand_btn.isEnabled())
        self.assertTrue(win.right_pane.drawing_view.reset_zoom_btn.isEnabled())

        # Tentar desenhar no painel somente leitura não cria traços nem dispara auto-save
        right_saved_events: list[tuple[Path, str]] = []
        win.right_pane.drawing_view.saved.connect(lambda p, t: right_saved_events.append((p, t)))
        _draw_stroke(win.right_pane.drawing_view, 120.0)
        self.assertEqual(win.right_pane.drawing_view.canvas.stroke_count, 0)
        self.assertFalse(win.right_pane.drawing_view.is_dirty)
        self.assertFalse(win.right_pane.drawing_view.save_async())
        self.assertEqual(right_saved_events, [])

        # Desenha no painel esquerdo (editável) e salva -> atualização passiva debounced no direito
        win.set_active_pane(win.left_pane)
        win.left_pane.drawing_view.canvas.setFocus()
        _draw_stroke(win.left_pane.drawing_view, 160.0)
        win.left_pane.drawing_view.flush()
        self._app.processEvents()

        self.assertTrue(win._passive_sync_timer.isActive())
        win._flush_passive_sync()
        self._app.processEvents()

        self.assertEqual(win.right_pane.drawing_view.canvas.stroke_count, 1)
        self.assertFalse(win.right_pane.drawing_view.is_dirty)
        # Nenhum evento `saved` foi disparado pelo painel somente leitura (zero loop)
        self.assertEqual(right_saved_events, [])
        self.assertIs(win.active_pane, win.left_pane)

        # Fechar painel direito preserva o traço gravado no disco
        win.close_split_view()
        self._app.processEvents()
        disk_doc = loads_document(storage.read_note(shared_draw))
        self.assertEqual(len(disk_doc.pages[0].strokes), 1)

    def test_read_only_pane_promoted_to_editable_when_peer_switches_or_closes(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        draw_a = storage.create_drawing(self.workspace, "DesenhoA")
        storage.write_note(nota_a, "# A inicial")
        storage.write_note(nota_b, "# B inicial")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        # Abre NotaA duplicada no painel direito -> direito fica somente leitura
        win.open_note_to_side(nota_a)
        self._app.processEvents()
        self.assertFalse(win.left_pane.read_only)
        self.assertTrue(win.right_pane.read_only)

        # 1. Trocar o arquivo do painel editável (esquerdo) promove o direito para editável
        win.set_active_pane(win.left_pane)
        win.open_note(nota_b)
        self._app.processEvents()
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_b.resolve())
        self.assertEqual(win.right_pane.current.resolve(), nota_a.resolve())
        self.assertFalse(win.left_pane.read_only)
        self.assertFalse(win.right_pane.read_only)
        self.assertTrue(win.right_pane.read_only_badge.isHidden())
        self.assertFalse(win.right_pane.editor.read_only)

        # Painel direito agora salva normalmente
        win.right_pane.editor.simulate_edit("# A editada após promoção", auto_save=True)
        self.assertEqual(storage.read_note(nota_a), "# A editada após promoção")

        # 2. Abrir NotaA (já aberta no direito) no painel esquerdo coloca o esquerdo em somente leitura
        win.set_active_pane(win.left_pane)
        win.open_note(nota_a)
        self._app.processEvents()
        self.assertTrue(win.left_pane.read_only)
        self.assertFalse(win.left_pane.read_only_badge.isHidden())
        self.assertFalse(win.right_pane.read_only)
        self.assertTrue(win.right_pane.read_only_badge.isHidden())

        # Edita no painel direito (editável) sem salvar ainda e fecha o painel direito via ×:
        # deve salvar, sincronizar o conteúdo final no esquerdo e promover o esquerdo para editável
        win.right_pane.editor.simulate_edit("# A final antes de fechar direito", auto_save=False)
        assert win.right_pane.close_btn is not None
        win.right_pane.close_btn.click()
        self._app.processEvents()

        self.assertFalse(win.is_split_open)
        self.assertEqual(storage.read_note(nota_a), "# A final antes de fechar direito")
        self.assertFalse(win.left_pane.read_only)
        self.assertTrue(win.left_pane.read_only_badge.isHidden())
        self.assertFalse(win.left_pane.editor.read_only)
        self.assertEqual(win.left_pane.editor.markdown, "# A final antes de fechar direito")

        # 3. Mesmo fluxo para desenho (.taedraw): direito é dono, esquerdo abre duplicado (somente leitura);
        # ao fechar direito, esquerdo é promovido e volta a ter ferramentas de desenho habilitadas
        win.open_note(nota_b)
        win.open_note_to_side(draw_a)
        self._app.processEvents()
        win.set_active_pane(win.left_pane)
        win.open_note(draw_a)
        self._app.processEvents()
        self.assertTrue(win.left_pane.read_only)
        self.assertFalse(win.left_pane.drawing_view.pen_btn.isEnabled())
        self.assertFalse(win.right_pane.read_only)

        _draw_stroke(win.right_pane.drawing_view, 200.0)
        win.right_pane.close_btn.click()
        self._app.processEvents()

        self.assertFalse(win.is_split_open)
        self.assertFalse(win.left_pane.read_only)
        self.assertFalse(win.left_pane.drawing_view.read_only)
        self.assertTrue(win.left_pane.drawing_view.pen_btn.isEnabled())
        self.assertEqual(win.left_pane.drawing_view.canvas.stroke_count, 1)

    def test_close_right_pane_button_flushes_pending_edits_without_data_loss(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        draw_c = storage.create_drawing(self.workspace, "DesenhoC")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B inicial")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note_to_side(nota_b)
        self._app.processEvents()

        # Deixa edição pendente (dirty) no painel direito e clica no botão compacto ×
        win.right_pane.editor.simulate_edit("# B salvo ao fechar", auto_save=False)
        self.assertTrue(win.right_pane.editor.dirty)
        assert win.right_pane.close_btn is not None
        win.right_pane.close_btn.click()
        self._app.processEvents()

        self.assertFalse(win.is_split_open)
        self.assertTrue(win.right_pane.isHidden())
        self.assertEqual(storage.read_note(nota_b), "# B salvo ao fechar")
        self.assertIs(win.active_pane, win.left_pane)
        assert win.left_pane.current is not None
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())

        # Também garante flush sem perda ao fechar um desenho com traço pendente no painel direito
        win.open_note_to_side(draw_c)
        self._app.processEvents()
        _draw_stroke(win.right_pane.drawing_view, 180.0)
        self.assertTrue(win.right_pane.drawing_view.is_dirty)
        win.right_pane.close_btn.click()
        self._app.processEvents()

        self.assertFalse(win.is_split_open)
        disk_doc = loads_document(storage.read_note(draw_c))
        self.assertEqual(len(disk_doc.pages[0].strokes), 1)

    def test_rename_and_delete_item_open_in_right_pane(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note_to_side(nota_b)
        self._app.processEvents()

        # Renomear arquivo aberto no painel direito atualiza referência e cabeçalho do painel
        win.rename_note(nota_b, "NotaBRenomeada")
        self._app.processEvents()
        renamed = self.workspace / "NotaBRenomeada.md"
        self.assertTrue(renamed.is_file())
        assert win.left_pane.current is not None and win.right_pane.current is not None
        self.assertEqual(win.right_pane.current.resolve(), renamed.resolve())
        self.assertEqual(win.right_pane.header_title.text(), "NotaBRenomeada")
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())

        # Clicar no cabeçalho do painel esquerdo ativa o painel esquerdo via eventFilter
        from PySide6.QtGui import QMouseEvent

        click_ev = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(5.0, 5.0),
            QPointF(5.0, 5.0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(win.left_pane.header, click_ev)
        self._app.processEvents()
        self.assertIs(win.active_pane, win.left_pane)

    def test_atomic_write_retries_transient_permission_error_on_windows_replace(self) -> None:
        nota = storage.create_note(self.workspace, "NotaRetry")
        storage.write_note(nota, "# Original")

        real_replace = os.replace
        calls = {"n": 0}

        def flaky_replace(src, dst):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError("Simulated Windows transient lock (WinError 5)")
            return real_replace(src, dst)

        with mock.patch.object(storage.os, "replace", side_effect=flaky_replace), mock.patch.object(
            storage.time, "sleep", return_value=None
        ):
            changed = storage.write_note(nota, "# Editada apos retry")

        self.assertTrue(changed)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(storage.read_note(nota), "# Editada apos retry")


if __name__ == "__main__":
    unittest.main()
