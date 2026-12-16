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
        self._scroll_y: float = 0.0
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

    def scroll_position(self) -> float:
        return self._scroll_y

    def set_scroll_position(self, y: float) -> None:
        self._scroll_y = max(0.0, float(y))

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
        self._scroll_y = 0.0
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
        self.assertTrue(win.left_pane.header.isHidden())
        self.assertIs(bar.parent(), win.inline_tab_host)
        self.assertFalse(win.inline_tab_host.isHidden())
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

    def test_markdown_tab_lru_cache_invalidation_and_scroll_zoom_preservation(self) -> None:
        notes = [storage.create_note(self.workspace, f"Nota{i}") for i in range(7)]
        for i, p in enumerate(notes):
            storage.write_note(p, f"# Conteúdo inicial {i}")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(notes[0])
        self._app.processEvents()

        # Define zoom e scroll específicos em Nota0
        win.left_pane.set_zoom_factor(1.35)
        win.left_pane.editor.set_scroll_position(420.0)

        # Abre Nota1 (com zoom/scroll próprios) e volta para Nota0 -> cache hit sem reler disco
        win.open_note(notes[1])
        self._app.processEvents()
        win.left_pane.set_zoom_factor(0.9)
        win.left_pane.editor.set_scroll_position(110.0)

        hits_before = win.left_pane._md_cache_hits
        with mock.patch.object(storage, "read_note", wraps=storage.read_note) as spy_read:
            win.open_note(notes[0])
            self._app.processEvents()
            self.assertEqual(spy_read.call_count, 0)
        self.assertEqual(win.left_pane._md_cache_hits, hits_before + 1)
        self.assertAlmostEqual(win.left_pane.zoom_factor, 1.35, places=2)
        self.assertAlmostEqual(win.left_pane.editor.scroll_position(), 420.0, places=1)

        # Modificação externa em Nota1 invalida o cache e recarrega o texto novo do disco
        storage.write_note(notes[1], "# Conteúdo alterado externamente em Nota1")
        with mock.patch.object(storage, "read_note", wraps=storage.read_note) as spy_read:
            win.open_note(notes[1])
            self._app.processEvents()
            self.assertEqual(spy_read.call_count, 1)
        self.assertEqual(win.left_pane.editor.markdown, "# Conteúdo alterado externamente em Nota1")

        # Abrir 7 notas respeita limite LRU de 5 entradas no cache do painel
        for p in notes[2:]:
            win.open_note(p)
            self._app.processEvents()
        self.assertLessEqual(len(win.left_pane._md_cache), 5)

    def test_drawing_tab_lru_scene_cache_async_save_and_invalidation(self) -> None:
        from mdnotes.drawing_model import Stroke, dumps_document, loads_document

        draw_a = storage.create_drawing(self.workspace, "QuadroA")
        draw_b = storage.create_drawing(self.workspace, "QuadroB")
        nota_c = storage.create_note(self.workspace, "NotaC")
        storage.write_note(nota_c, "# Nota C")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(draw_a)
        self._app.processEvents()

        dv = win.left_pane.drawing_view
        # Desenha um traço em QuadroA (fica dirty) e ajusta zoom/scroll
        c = dv.canvas
        c.begin_stroke(QPointF(100.0, 120.0), 0.7)
        c.extend_stroke(QPointF(260.0, 180.0), 0.7)
        c.end_stroke()
        c.set_zoom_scale(1.45)
        scene_a = c._scene
        self.assertEqual(c.stroke_count, 1)
        self.assertTrue(dv.is_dirty)

        # Trocar para QuadroB dispara save_async (sem flush síncrono bloqueante) e guarda cena de A no LRU
        with mock.patch.object(dv, "flush", wraps=dv.flush) as spy_flush:
            win.open_note(draw_b)
            self._app.processEvents()
            self.assertEqual(spy_flush.call_count, 0)

        # Aguarda o worker de background concluir a escrita atômica de QuadroA
        dv.wait_for_async_saves(5000)
        self._app.processEvents()
        disk_a = loads_document(storage.read_note(draw_a))
        self.assertEqual(len(disk_a.pages[0].strokes), 1)

        # Alterna para NotaC (.md) e depois volta para QuadroA -> reutiliza cena hidratada do cache LRU!
        win.open_note(nota_c)
        self._app.processEvents()

        hits_before = dv._cache_hits
        with mock.patch.object(storage, "read_note", wraps=storage.read_note) as spy_read:
            win.open_note(draw_a)
            self._app.processEvents()
            self.assertEqual(spy_read.call_count, 0)

        self.assertEqual(dv._cache_hits, hits_before + 1)
        self.assertIs(dv.canvas._scene, scene_a)
        self.assertEqual(dv.canvas.stroke_count, 1)
        self.assertAlmostEqual(dv.canvas.scale_factor, 1.45, places=2)

        # Alteração externa em QuadroB invalida o cache e recarrega o novo traço do disco
        doc_b = loads_document(storage.read_note(draw_b))
        doc_b.pages[0].strokes.append(
            Stroke(
                id="ext-1",
                color="#2563eb",
                width=2.4,
                highlighter=False,
                points=[(20.0, 20.0, 0.7), (90.0, 80.0, 0.7)],
            )
        )
        storage.write_note(draw_b, dumps_document(pages=doc_b.pages))
        with mock.patch.object(storage, "read_note", wraps=storage.read_note) as spy_read:
            win.open_note(draw_b)
            self._app.processEvents()
            self.assertEqual(spy_read.call_count, 1)
        self.assertEqual(dv.canvas.stroke_count, 1)

    def test_drawing_canvas_batch_load_disables_updates_and_signals(self) -> None:
        from mdnotes.drawing.canvas import DrawingCanvas
        from mdnotes.drawing_model import Drawing, DrawingPage, Stroke

        strokes = [
            Stroke(
                id=f"s-{i}",
                color="ink",
                width=2.0,
                highlighter=False,
                points=[(10.0 + i, 20.0, 0.6), (40.0 + i, 60.0, 0.6)],
            )
            for i in range(120)
        ]
        doc = Drawing(
            pages=[DrawingPage(page_id="page-1", strokes=strokes)],
        )

        canvas = DrawingCanvas()
        observed_states: list[tuple[bool, bool, bool]] = []
        orig_add_stroke = canvas.add_stroke

        def spy_add_stroke(stroke, page_id=None):
            observed_states.append(
                (canvas.updatesEnabled(), canvas.signalsBlocked(), canvas._scene.signalsBlocked())
            )
            return orig_add_stroke(stroke, page_id=page_id)

        with mock.patch.object(canvas, "add_stroke", side_effect=spy_add_stroke):
            canvas.load_document(doc)

        self.assertEqual(canvas.stroke_count, 120)
        self.assertEqual(len(observed_states), 120)
        self.assertTrue(all(st == (False, True, True) for st in observed_states))
        # Após o carregamento em lote, updates e sinais são restaurados corretamente
        self.assertTrue(canvas.updatesEnabled())
        self.assertFalse(canvas.signalsBlocked())
        self.assertFalse(canvas._scene.signalsBlocked())
        canvas.cleanup()
        canvas.deleteLater()

    def test_large_2000_stroke_drawing_load_and_5_tab_switches_under_250ms(self) -> None:
        import time

        from PySide6.QtWidgets import QGraphicsScene, QGraphicsView

        from mdnotes.drawing.view import DRAWING_TAB_CACHE_MAX
        from mdnotes.drawing_model import DrawingPage, Stroke, dumps_document

        heavy_draw = storage.create_drawing(self.workspace, "CadernoPesado")
        other_draw = storage.create_drawing(self.workspace, "CadernoLeve")
        third_draw = storage.create_drawing(self.workspace, "CadernoExtra")
        note_md = storage.create_note(self.workspace, "Resumo")
        storage.write_note(note_md, "# Resumo rápido")

        strokes = [
            Stroke(
                id=f"heavy-{i}",
                color="ink",
                width=2.0,
                highlighter=False,
                points=[
                    (20.0 + (i % 60) * 10.0, 20.0 + (i // 60) * 14.0, 0.6),
                    (32.0 + (i % 60) * 10.0, 26.0 + (i // 60) * 14.0, 0.6),
                ],
            )
            for i in range(2000)
        ]
        storage.write_note(
            heavy_draw,
            dumps_document(pages=[DrawingPage(page_id="page-1", strokes=strokes)]),
        )

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(note_md)
        win.open_note(other_draw)
        self._app.processEvents()

        # Mede carregamento inicial de 2.000 traços + 5 alternâncias rápidas entre abas
        t0 = time.perf_counter()
        win.open_note(heavy_draw)
        for idx in range(5):
            target = other_draw if idx % 2 == 0 else heavy_draw
            win.open_note(target)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._app.processEvents()

        # Garante que o fluxo completo fique abaixo de 250ms em offscreen
        self.assertLess(
            elapsed_ms,
            250.0,
            msg=f"Carregamento 2000 traços + 5 trocas de aba levou {elapsed_ms:.1f}ms (limite 250ms)",
        )

        # Volta para heavy_draw e valida integridade da cena, efeitos e flags de update/sinais
        win.open_note(heavy_draw)
        self._app.processEvents()
        dv = win.left_pane.drawing_view
        canvas = dv.canvas
        self.assertEqual(canvas.stroke_count, 2000)
        self.assertTrue(canvas.updatesEnabled())
        self.assertTrue(canvas.viewport().updatesEnabled())
        self.assertFalse(canvas.signalsBlocked())
        self.assertFalse(canvas._scene.signalsBlocked())
        self.assertEqual(
            canvas._scene.itemIndexMethod(),
            QGraphicsScene.ItemIndexMethod.BspTreeIndex,
        )
        self.assertEqual(
            canvas.viewportUpdateMode(),
            QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate,
        )
        self.assertIsNone(canvas._pages[0].graphicsEffect())
        self.assertTrue(canvas._pages[0].has_page_shadow)

        # Cache de cenas hidratadas respeita o teto reduzido (<= 2)
        win.open_note(third_draw)
        win.open_note(other_draw)
        self._app.processEvents()
        self.assertEqual(DRAWING_TAB_CACHE_MAX, 2)
        self.assertLessEqual(len(dv._doc_cache), DRAWING_TAB_CACHE_MAX)

    def test_split_view_free_resizing_with_six_plus_tabs_per_pane(self) -> None:
        notes = [storage.create_note(self.workspace, f"DocumentoMuitoLongo{i}") for i in range(6)]
        draw_a = storage.create_drawing(self.workspace, "CadernoSplitA")
        draw_b = storage.create_drawing(self.workspace, "CadernoSplitB")

        win = self._make_window()
        win.resize(1280, 760)
        win.set_folder(self.workspace)
        # Oculta sidebars para dar largura limpa ao workspace_splitter
        win._set_sidebar_visible(False)
        win._set_right_sidebar_visible(False)
        self._app.processEvents()

        # Abre 7 abas no painel esquerdo (6 notas + 1 desenho)
        for p in notes:
            win.open_note(p, pane=win.left_pane)
        win.open_note(draw_a, pane=win.left_pane)

        # Abre Split View e abre 7 abas no painel direito (6 notas + 1 desenho)
        win.open_split_view(path=draw_b)
        for p in notes:
            win.open_note(p, pane=win.right_pane)
        win.open_note(draw_b, pane=win.right_pane)
        self._app.processEvents()

        self.assertGreaterEqual(win.left_pane.tab_bar.count(), 7)
        self.assertGreaterEqual(win.right_pane.tab_bar.count(), 7)

        # Janela principal não ultrapassa a largura configurada
        self.assertLessEqual(win.width(), 1280)

        # minimumSizeHint de cada painel permanece compacto (<= 280px)
        self.assertLessEqual(win.left_pane.minimumSizeHint().width(), 280)
        self.assertLessEqual(win.right_pane.minimumSizeHint().width(), 280)
        self.assertEqual(win.left_pane.tab_bar.minimumSizeHint().width(), 0)
        self.assertEqual(win.left_pane.drawing_view._toolbar.minimumSizeHint().width(), 0)

        # Divisor do Split View pode ser movido livremente para 25%/75% e 75%/25%
        splitter = win.workspace_splitter
        total = sum(splitter.sizes())
        self.assertGreaterEqual(total, 800)

        left_25 = int(total * 0.25)
        right_75 = total - left_25
        splitter.setSizes([left_25, right_75])
        self._app.processEvents()
        sizes_25_75 = splitter.sizes()
        self.assertLessEqual(abs(sizes_25_75[0] - left_25), 10)
        self.assertLessEqual(abs(sizes_25_75[1] - right_75), 10)

        left_75 = int(total * 0.75)
        right_25 = total - left_75
        splitter.setSizes([left_75, right_25])
        self._app.processEvents()
        sizes_75_25 = splitter.sizes()
        self.assertLessEqual(abs(sizes_75_25[0] - left_75), 10)
        self.assertLessEqual(abs(sizes_75_25[1] - right_25), 10)

    def test_inline_header_tabs_single_pane_calendar_flashcards_and_split_transitions(self) -> None:
        from PySide6.QtWidgets import QSizePolicy

        from mdnotes.window import TAB_CALENDAR, TAB_FLASHCARDS, TAB_NOTES

        nota_a = storage.create_note(self.workspace, "NotaInlineA")
        nota_b = storage.create_note(self.workspace, "NotaInlineB")
        storage.write_note(nota_a, "# A")
        storage.write_note(nota_b, "# B")

        win = self._make_window()
        win.set_folder(self.workspace)
        win.open_note(nota_a)
        win.open_note(nota_b)
        self._app.processEvents()

        # 1. Modo Notas em painel único: DocumentTabBar inline na TopBar ao lado de Notas|Calendário|Flashcards
        self.assertFalse(win.is_split_open)
        self.assertIs(win.left_pane.tab_bar.parent(), win.inline_tab_host)
        self.assertTrue(win.topbar.isAncestorOf(win.left_pane.tab_bar))
        self.assertTrue(bool(win.left_pane.tab_bar.property("inline")))
        self.assertFalse(win.inline_tab_host.isHidden())
        self.assertFalse(win.topbar_tabs_divider.isHidden())
        self.assertTrue(win.left_pane.header.isHidden())
        self.assertEqual(
            win.left_pane.tab_bar.sizePolicy().horizontalPolicy(),
            QSizePolicy.Policy.Expanding,
        )
        self.assertGreater(
            win.inline_tab_host.geometry().left(),
            win.view_tab_bar.geometry().right(),
        )

        # 2. Alternar para Calendário oculta a DocumentTabBar inline e o divisor
        win.set_active_tab(TAB_CALENDAR)
        self._app.processEvents()
        self.assertTrue(win.inline_tab_host.isHidden())
        self.assertTrue(win.topbar_tabs_divider.isHidden())
        self.assertTrue(win.left_pane.header.isHidden())

        # 3. Alternar para Flashcards mantém a DocumentTabBar inline oculta
        win.set_active_tab(TAB_FLASHCARDS)
        self._app.processEvents()
        self.assertTrue(win.inline_tab_host.isHidden())
        self.assertTrue(win.topbar_tabs_divider.isHidden())

        # 4. Voltar para Notas restaura a DocumentTabBar inline no cabeçalho unificado
        win.set_active_tab(TAB_NOTES)
        self._app.processEvents()
        self.assertIs(win.left_pane.tab_bar.parent(), win.inline_tab_host)
        self.assertFalse(win.inline_tab_host.isHidden())
        self.assertFalse(win.topbar_tabs_divider.isHidden())
        self.assertTrue(win.left_pane.header.isHidden())
        self.assertEqual(win.left_pane.tab_bar.count(), 2)

        # 5. Ativar Split View (Ctrl+\): oculta host inline e exibe abas independentes por painel
        win.toggle_split_view()
        self._app.processEvents()
        self.assertTrue(win.is_split_open)
        self.assertTrue(win.inline_tab_host.isHidden())
        self.assertTrue(win.topbar_tabs_divider.isHidden())
        self.assertIs(win.left_pane.tab_bar.parent(), win.left_pane.header)
        self.assertIs(win.right_pane.tab_bar.parent(), win.right_pane.header)
        self.assertFalse(bool(win.left_pane.tab_bar.property("inline")))
        self.assertFalse(win.left_pane.header.isHidden())
        self.assertFalse(win.right_pane.header.isHidden())

        # 6. Sair do Split View (Ctrl+\): retorna para cabeçalho unificado sem linha extra
        win.toggle_split_view()
        self._app.processEvents()
        self.assertFalse(win.is_split_open)
        self.assertIs(win.left_pane.tab_bar.parent(), win.inline_tab_host)
        self.assertTrue(bool(win.left_pane.tab_bar.property("inline")))
        self.assertFalse(win.inline_tab_host.isHidden())
        self.assertFalse(win.topbar_tabs_divider.isHidden())
        self.assertTrue(win.left_pane.header.isHidden())


if __name__ == "__main__":
    unittest.main()
