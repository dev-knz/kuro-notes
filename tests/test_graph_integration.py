"""Testes de integração do Painel de Backlinks, aba/Split View do Grafo, sync e Command Palette (Commit 6)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import QApplication, QWidget

from mdnotes import i18n, storage
from mdnotes import window as window_mod
from mdnotes.graph_view import MODE_GLOBAL, MODE_LOCAL
from mdnotes.right_sidebar import TOOL_CONNECTIONS, TOOL_POMODORO


class _StubEditor(QWidget):
    saveRequested = Signal(str, str)
    imagePasteRequested = Signal(str, str)
    noteLinkClicked = Signal(str)
    tagClicked = Signal(str)
    metaUpdated = Signal(dict)
    exportPdfRequested = Signal()
    exportHtmlRequested = Signal()
    ready = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.doc_id: str | None = None
        self.markdown: str = ""
        self.read_only: bool = False
        self.link_targets: list[dict] = []
        self._zoom: float = 1.0

    def set_theme(self, _name: str, _bg: str) -> None:
        pass

    def set_read_only(self, read_only: bool) -> None:
        self.read_only = bool(read_only)

    def setZoomFactor(self, zoom: float) -> None:
        self._zoom = float(zoom)

    def zoomFactor(self) -> float:
        return self._zoom

    def set_base_dir(self, _folder: Path | None) -> None:
        pass

    def set_doc_id(self, path: Path) -> None:
        self.doc_id = str(path)

    def set_link_targets(self, targets: list[dict]) -> None:
        self.link_targets = list(targets)

    def focus_editor(self) -> None:
        self.setFocus()

    def load_document(self, path: Path, markdown: str, focus: bool = False, preserve_scroll: bool = False) -> None:
        self.doc_id = str(path)
        self.markdown = markdown

    def show_empty(self, _message: str | None = None) -> None:
        self.doc_id = None
        self.markdown = ""

    def flush(self, callback) -> None:
        callback(None)

    def cleanup(self) -> None:
        pass


class TestGraphAndBacklinksIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _make_window(self, root: Path, cfg_dir: Path) -> window_mod.MainWindow:
        ini = cfg_dir / "settings.ini"
        settings = QSettings(str(ini), QSettings.Format.IniFormat)
        with (
            mock.patch.object(window_mod, "EditorView", _StubEditor),
            mock.patch.object(window_mod, "QSettings", return_value=settings),
        ):
            win = window_mod.MainWindow()
        win.resize(1200, 760)
        win.set_folder(root)
        return win

    def test_graph_tab_split_view_live_sync_sidecars_pomodoro_and_palette(self) -> None:
        prev_lang = i18n.get_language()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp).resolve()
                vault = base / "vault"
                cfg = base / "cfg"
                vault.mkdir()
                cfg.mkdir()

                a_path = (vault / "A.md").resolve()
                b_path = (vault / "B.md").resolve()
                pdf_path = (vault / "Apostila.pdf").resolve()
                sidecar_path = (vault / ".Apostila.pdf.taedraw").resolve()

                a_path.write_text("Ver [[B]] e [[Apostila.pdf]] #estudo\n", encoding="utf-8")
                b_path.write_text("Nota alvo com #revisao\n", encoding="utf-8")
                pdf_path.write_bytes(b"%PDF-1.4\n")
                sidecar_path.write_text("{}", encoding="utf-8")

                win = self._make_window(vault, cfg)
                try:
                    # 1. Sidecar .taedraw de PDF excluído do índice e dos alvos do editor
                    target_ids = [t["id"] for t in win.link_index.all_linkable_targets()]
                    self.assertIn("Apostila.pdf", target_ids)
                    self.assertNotIn(".Apostila.pdf.taedraw", target_ids)

                    # 2. Abre B.md: indicador de backlinks mostra "1 backlink" e painel lista A.md
                    win.open_note(b_path)
                    self._app.processEvents()
                    self.assertFalse(win.backlinks_count_btn.isHidden())
                    self.assertIn("1 backlink", win.backlinks_count_btn.text())

                    # 3. Alterna painel de Conexões sem quebrar Pomodoro
                    win.right_sidebar.set_active_tool(TOOL_POMODORO)
                    win.right_sidebar.start_pomodoro()
                    self.assertTrue(win.right_sidebar.is_pomodoro_running)

                    win.toggle_backlinks_panel()
                    self.assertEqual(win.right_sidebar.active_tool, TOOL_CONNECTIONS)
                    self.assertTrue(win.right_sidebar.is_pomodoro_running)  # timer preservado!
                    self.assertEqual(win.right_sidebar.backlinks_panel.mini_graph.center_node_id, "B.md")
                    win.right_sidebar.pause_pomodoro()

                    # 4. Abre Grafo Local em Split View ao lado de B.md
                    win.open_graph(mode=MODE_LOCAL, to_side=True)
                    self._app.processEvents()
                    self.assertTrue(win.is_split_open)
                    self.assertTrue(win.right_pane.is_graph())
                    self.assertEqual(win.right_pane.graph_view.center_node_id, "B.md")

                    # Ao trocar para A.md no painel esquerdo, grafo local à direita acompanha automaticamente
                    win.open_note(a_path, pane=win.left_pane)
                    win.set_active_pane(win.left_pane)
                    self._app.processEvents()
                    self.assertEqual(win.right_pane.graph_view.center_node_id, "A.md")

                    # Fixando (lock) o grafo, trocar para B.md não muda o centro do grafo
                    win.right_pane.graph_view.set_locked(True)
                    win.open_note(b_path, pane=win.left_pane)
                    self._app.processEvents()
                    self.assertEqual(win.right_pane.graph_view.center_node_id, "A.md")

                    # 5. Clicar em um nó do grafo abre a nota no painel principal
                    win._on_graph_node_open(win.right_pane, "A.md")
                    self._app.processEvents()
                    self.assertEqual(win.left_pane.current.resolve(), a_path)

                    # 6. Salvar nova ligação atualiza índice e backlinks ao vivo
                    c_path = (vault / "C.md").resolve()
                    c_path.write_text("Inicial\n", encoding="utf-8")
                    win._refresh_list()
                    win._write(c_path, "Aponta para [[B]]\n")
                    self.assertEqual(len(win.link_index.backlinks("B.md")), 2)

                    # Renomear / mover / excluir mantém índice consistente
                    c_renamed = storage.rename_note(c_path, "C2")
                    win._refresh_list()
                    self.assertIsNotNone(win.link_index.get_node("C2.md"))
                    self.assertIsNone(win.link_index.get_node("C.md"))
                    self.assertEqual(len(win.link_index.backlinks("B.md")), 2)

                    c_renamed.unlink()
                    win._refresh_list()
                    self.assertIsNone(win.link_index.get_node("C2.md"))
                    self.assertEqual(len(win.link_index.backlinks("B.md")), 1)

                    # 7. Clicar em #tag abre Grafo Global filtrado por #tag
                    win._on_tag_clicked(win.left_pane, "estudo")
                    self._app.processEvents()
                    self.assertTrue(win.active_pane.is_graph())
                    self.assertEqual(win.active_pane.graph_view.mode, MODE_GLOBAL)
                    self.assertEqual(win.active_pane.graph_view.filter_text, "#estudo")

                    # 8. Comandos da Command Palette presentes e funcionais
                    cmd_ids = {c.command_id for c in win._build_palette_commands()}
                    self.assertIn("graph.open_local", cmd_ids)
                    self.assertIn("graph.open_global", cmd_ids)
                    self.assertIn("graph.open_side", cmd_ids)
                    self.assertIn("graph.toggle_backlinks", cmd_ids)
                    self.assertIn("graph.tag.estudo", cmd_ids)

                    # 9. Troca de idioma ao vivo (retranslate_ui)
                    i18n.set_language("en")
                    win.retranslate_ui()
                    self.assertEqual(
                        win.right_sidebar.tab_connections_btn.accessibleName(), "Connections"
                    )
                    i18n.set_language("pt_BR")
                    win.retranslate_ui()
                    self.assertEqual(
                        win.right_sidebar.tab_connections_btn.accessibleName(), "Conexões"
                    )
                finally:
                    win.close()
                    win.deleteLater()
        finally:
            i18n.set_language(prev_lang)


if __name__ == "__main__":
    unittest.main()
