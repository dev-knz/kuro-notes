"""Testes unitários da Barra de Abas por Painel (DocumentTabBar) e persistência de sessão."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSettings, Qt, Signal
from PySide6.QtGui import QMouseEvent, QShortcut
from PySide6.QtWidgets import QApplication, QWidget

from mdnotes import storage, theme
from mdnotes import window as window_mod


class _StubTabEditor(QWidget):
    """Editor Markdown determinístico para testes da barra de abas."""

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
        self.empty_shown: bool = False
        self._zoom: float = 1.0
        self.base_dir: Path | None = None

    def set_theme(self, _name: str, _bg: str) -> None:
        pass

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
        self.setFocus()

    def load_document(
        self,
        path: Path,
        markdown: str,
        focus: bool = False,
        preserve_scroll: bool = False,
    ) -> None:
        _ = (focus, preserve_scroll)
        self.doc_id = str(path)
        self.markdown = markdown
        self.dirty = False
        self.empty_shown = False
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
        pass


class DocumentTabsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="tae-tabs-")).resolve()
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
        from PySide6.QtCore import QEvent

        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self._app.processEvents()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_window(self, ini_name: str = "tabs.ini") -> window_mod.MainWindow:
        settings = QSettings(str(self.root / ini_name), QSettings.Format.IniFormat)
        with mock.patch.object(window_mod, "EditorView", _StubTabEditor):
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

    def _click_widget(self, widget: QWidget) -> None:
        ev = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(6.0, 6.0),
            QPointF(6.0, 6.0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, ev)
        self._app.processEvents()

    def test_open_multiple_tabs_no_duplicate_and_tooltips_and_icons(self) -> None:
        import pymupdf

        sub = storage.create_subfolder(self.workspace, "Projeto")
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(sub, "NotaB")
        draw_c = storage.create_drawing(self.workspace, "EsbocoC")
        pdf_d = self.workspace / "Apostila.pdf"
        doc = pymupdf.open()
        doc.new_page(width=595, height=842)
        doc.save(str(pdf_d))
        doc.close()

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note(nota_b)
        win.open_note(draw_c)
        win.open_note(pdf_d)
        self._app.processEvents()

        bar = win.left_pane.tab_bar
        self.assertFalse(win.left_pane.header.isHidden())
        self.assertTrue(win.title_label.isHidden())
        self.assertEqual(bar.count(), 4)
        self.assertEqual(
            bar.paths(),
            [pdf_d.resolve(), nota_a.resolve(), nota_b.resolve(), draw_c.resolve()],
        )
        self.assertEqual(bar.active_path(), pdf_d.resolve())

        # Reabrir NotaA pela barra lateral ativa a aba existente sem duplicar
        win.sidebar.noteActivated.emit(nota_a)
        self._app.processEvents()
        self.assertEqual(bar.count(), 4)
        self.assertEqual(bar.active_path(), nota_a.resolve())
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())

        # Verifica nome curto, tooltip relativo completo e ícones
        tab_b = bar.tab_for(nota_b)
        tab_c = bar.tab_for(draw_c)
        tab_d = bar.tab_for(pdf_d)
        assert tab_b is not None and tab_c is not None and tab_d is not None
        self.assertEqual(tab_b.title_label.text(), "NotaB")
        self.assertEqual(tab_b.toolTip(), "Projeto/NotaB.md")
        self.assertEqual(tab_c.title_label.text(), "EsbocoC")
        self.assertEqual(tab_c.toolTip(), "EsbocoC.taedraw")
        self.assertEqual(tab_d.title_label.text(), "Apostila")
        self.assertEqual(tab_d.toolTip(), "Apostila.pdf")
        for tab in (tab_b, tab_c, tab_d):
            self.assertFalse(tab.icon_label.pixmap().isNull())

        # QSS inclui estilos de DocumentTabBar e DocumentTab nos temas claro e escuro
        for theme_name in (theme.LIGHT, theme.DARK):
            qss = theme.stylesheet(theme.palette(theme_name))
            self.assertIn("QWidget#DocumentTabBar", qss)
            self.assertIn('QFrame#DocumentTab[active="true"]', qss)
            self.assertIn("QFrame#DocumentTabDirtyDot", qss)
            self.assertIn("QLabel#DocumentTabReadOnlyBadge", qss)

    def test_click_tab_switches_document_and_shows_dirty_dot(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        storage.write_note(nota_a, "# Conteúdo A")
        storage.write_note(nota_b, "# Conteúdo B")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note(nota_b)
        self._app.processEvents()

        bar = win.left_pane.tab_bar
        tab_a = bar.tab_for(nota_a)
        tab_b = bar.tab_for(nota_b)
        assert tab_a is not None and tab_b is not None

        # Indicador sutil de alterações não salvas aparece antes do salvamento
        self.assertTrue(tab_b.dirty_dot.isHidden())
        win.left_pane.editor.simulate_edit("# B alterado", auto_save=False)
        self._app.processEvents()
        self.assertFalse(tab_b.dirty_dot.isHidden())

        # Clicar na aba A salva B (flush) e alterna imediatamente para A
        self._click_widget(tab_a)
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())
        self.assertEqual(bar.active_path(), nota_a.resolve())
        self.assertTrue(tab_a.is_active)
        self.assertFalse(tab_b.is_active)
        self.assertEqual(storage.read_note(nota_b), "# B alterado")

    def test_close_active_tab_falls_back_to_neighbor_and_empty_state(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        nota_c = storage.create_note(self.workspace, "NotaC")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")
        storage.write_note(nota_c, "# C")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note(nota_b)
        win.open_note(nota_c)
        win.open_note(nota_b)  # ativa B (aba do meio)
        self._app.processEvents()

        bar = win.left_pane.tab_bar
        self.assertEqual(bar.active_path(), nota_b.resolve())

        # Fechar B (meio) ativa a vizinha mais próxima à direita (C)
        tab_b = bar.tab_for(nota_b)
        assert tab_b is not None
        tab_b.close_btn.click()
        self._app.processEvents()
        self.assertEqual(bar.paths(), [nota_a.resolve(), nota_c.resolve()])
        self.assertEqual(win.left_pane.current.resolve(), nota_c.resolve())

        # Fechar C (última à direita) ativa a vizinha à esquerda (A)
        tab_c = bar.tab_for(nota_c)
        assert tab_c is not None
        tab_c.close_btn.click()
        self._app.processEvents()
        self.assertEqual(bar.paths(), [nota_a.resolve()])
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())

        # Fechar A (última aba restante) exibe o estado vazio padrão
        tab_a = bar.tab_for(nota_a)
        assert tab_a is not None
        tab_a.close_btn.click()
        self._app.processEvents()
        self.assertEqual(bar.count(), 0)
        self.assertIsNone(win.left_pane.current)
        self.assertTrue(win.left_pane.editor.empty_shown)

    def test_keyboard_shortcuts_ctrl_w_and_ctrl_tab_cycle(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        nota_c = storage.create_note(self.workspace, "NotaC")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note(nota_b)
        win.open_note(nota_c)
        win.open_note(nota_a)
        self._app.processEvents()

        sc_close = self._find_shortcut(win, "Ctrl+W")
        sc_next = self._find_shortcut(win, "Ctrl+Tab")
        sc_prev = self._find_shortcut(win, "Ctrl+Shift+Tab")
        self.assertIsNotNone(sc_close)
        self.assertIsNotNone(sc_next)
        self.assertIsNotNone(sc_prev)
        assert sc_close is not None and sc_next is not None and sc_prev is not None

        # Ctrl+Tab avança A -> B -> C -> A
        sc_next.activated.emit()
        self._app.processEvents()
        self.assertEqual(win.left_pane.current.resolve(), nota_b.resolve())

        sc_next.activated.emit()
        self._app.processEvents()
        self.assertEqual(win.left_pane.current.resolve(), nota_c.resolve())

        sc_next.activated.emit()
        self._app.processEvents()
        self.assertEqual(win.left_pane.current.resolve(), nota_a.resolve())

        # Ctrl+Shift+Tab volta A -> C
        sc_prev.activated.emit()
        self._app.processEvents()
        self.assertEqual(win.left_pane.current.resolve(), nota_c.resolve())

        # Ctrl+W fecha C e ativa B
        sc_close.activated.emit()
        self._app.processEvents()
        self.assertEqual(win.left_pane.tab_bar.paths(), [nota_a.resolve(), nota_b.resolve()])
        self.assertEqual(win.left_pane.current.resolve(), nota_b.resolve())

    def test_split_view_duplicate_tab_shows_read_only_badge(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_split_view()  # duplica NotaA no painel direito
        self._app.processEvents()

        left_tab = win.left_pane.tab_bar.tab_for(nota_a)
        right_tab = win.right_pane.tab_bar.tab_for(nota_a)
        assert left_tab is not None and right_tab is not None

        self.assertFalse(left_tab.is_read_only)
        self.assertTrue(left_tab.read_only_badge.isHidden())
        self.assertTrue(right_tab.is_read_only)
        self.assertFalse(right_tab.read_only_badge.isHidden())
        self.assertEqual(right_tab.read_only_badge.text(), "Somente leitura")

        # Abrir NotaB no painel esquerdo promove a aba duplicada do painel direito para editável
        win.set_active_pane(win.left_pane)
        win.open_note(nota_b)
        self._app.processEvents()

        self.assertFalse(win.right_pane.read_only)
        self.assertFalse(right_tab.is_read_only)
        self.assertTrue(right_tab.read_only_badge.isHidden())

    def test_session_persistence_and_restoration_ignores_missing_files(self) -> None:
        nota_a = storage.create_note(self.workspace, "NotaA")
        nota_b = storage.create_note(self.workspace, "NotaB")
        nota_c = storage.create_note(self.workspace, "NotaC")
        nota_d = storage.create_note(self.workspace, "NotaD")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")
        storage.write_note(nota_c, "# C")
        storage.write_note(nota_d, "# D")

        win1 = self._make_window(ini_name="persist.ini")
        win1.set_folder(self.workspace)
        win1.open_note(nota_a)
        win1.open_note(nota_b)
        win1.open_note(nota_c)
        win1.open_note(nota_b)  # ativa B no painel esquerdo

        # Abre Split View com D e C no painel direito (ativa D)
        win1.open_note_to_side(nota_c)
        win1.open_note(nota_d, pane=win1.right_pane)
        self._app.processEvents()

        win1._save_ui_state()

        # Remove NotaC do disco antes de reabrir o app
        nota_c.unlink()

        win2 = self._make_window(ini_name="persist.ini")
        win2.set_folder(self.workspace)
        self._app.processEvents()

        # Painel esquerdo restaura [NotaA, NotaB] com ativa = NotaB (NotaC ignorada silenciosamente)
        self.assertEqual(win2.left_pane.tab_bar.paths(), [nota_a.resolve(), nota_b.resolve()])
        self.assertEqual(win2.left_pane.tab_bar.active_path(), nota_b.resolve())
        self.assertEqual(win2.left_pane.current.resolve(), nota_b.resolve())

        # Painel direito restaura Split View com [NotaD] ativa (NotaC ignorada silenciosamente)
        self.assertTrue(win2.is_split_open)
        self.assertEqual(win2.right_pane.tab_bar.paths(), [nota_d.resolve()])
        self.assertEqual(win2.right_pane.tab_bar.active_path(), nota_d.resolve())
        self.assertEqual(win2.right_pane.current.resolve(), nota_d.resolve())


if __name__ == "__main__":
    unittest.main()
