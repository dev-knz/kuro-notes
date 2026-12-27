"""Testes do widget nativo GraphView (QGraphicsView) nos 3 temas (Commit 5)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from mdnotes import i18n
from mdnotes.graph_view import MODE_GLOBAL, MODE_LOCAL, GraphView
from mdnotes.link_index import LinkIndex
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES, stylesheet


class TestGraphView(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _build_vault(self, root: Path) -> LinkIndex:
        (root / "A.md").write_text("Link [[B]] e [[Fantasma]] #estudo\n", encoding="utf-8")
        (root / "B.md").write_text("Link [[C]] e [[Apostila.pdf]] #estudo\n", encoding="utf-8")
        (root / "C.md").write_text("Link [[D]] #direito\n", encoding="utf-8")
        (root / "D.md").write_text("Fim da cadeia\n", encoding="utf-8")
        (root / "Orfa.md").write_text("Sem conexões #isolada\n", encoding="utf-8")
        (root / "Apostila.pdf").write_bytes(b"%PDF-1.4\n")
        (root / ".Apostila.pdf.taedraw").write_text("{}", encoding="utf-8")

        return LinkIndex(root)

    def test_local_global_depth_filters_and_toggles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            idx = self._build_vault(Path(tmp).resolve())
            view = GraphView(preview=False)
            view.resize(720, 480)
            view.set_index(idx)
            view.set_mode(MODE_LOCAL)
            view.set_center_node("A.md")

            # Profundidade 1: A, B, unresolved:fantasma
            self.assertEqual(set(view.node_ids), {"A.md", "B.md", "unresolved:fantasma"})
            self.assertNotIn(".Apostila.pdf.taedraw", view.node_ids)

            # Desativa não criadas
            view.set_show_unresolved(False)
            self.assertEqual(set(view.node_ids), {"A.md", "B.md"})

            # Profundidade 2 alcança C e Apostila.pdf
            view.set_depth(2)
            self.assertIn("C.md", view.node_ids)
            self.assertIn("Apostila.pdf", view.node_ids)
            self.assertNotIn("D.md", view.node_ids)

            # Profundidade 3 alcança D
            view.set_depth(3)
            self.assertIn("D.md", view.node_ids)

            # Modo Global com e sem órfãos
            view.set_show_unresolved(True)
            view.set_mode(MODE_GLOBAL)
            self.assertIn("Orfa.md", view.node_ids)
            view.set_show_orphans(False)
            self.assertNotIn("Orfa.md", view.node_ids)

            # Filtro por #tag e busca textual
            view.set_show_orphans(True)
            view.set_filter("#direito")
            self.assertEqual(set(view.node_ids), {"C.md"})
            view.set_filter("Apostila")
            self.assertEqual(set(view.node_ids), {"Apostila.pdf"})

            view.close()
            view.deleteLater()

    def test_signals_preview_themes_and_retranslate(self) -> None:
        prev_lang = i18n.get_language()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                idx = self._build_vault(Path(tmp).resolve())

                # Modo completo: sinais de abrir / ghost
                view = GraphView(preview=False)
                opened: list[str] = []
                ghosts: list[tuple[str, str]] = []
                view.nodeOpenRequested.connect(opened.append)
                view.ghostCreateRequested.connect(lambda nid, title: ghosts.append((nid, title)))
                view.set_index(idx)
                view.set_mode(MODE_LOCAL)
                view.set_center_node("A.md")

                view._on_node_open(view._node_items["B.md"].node)
                view._on_node_open(view._node_items["unresolved:fantasma"].node)
                self.assertEqual(opened, ["B.md"])
                self.assertEqual(ghosts, [("unresolved:fantasma", "Fantasma")])

                # 3 temas sem conflito (Slate Blue distinto do Dark; controles flat/ghost)
                qss_blue = stylesheet(PALETTES[BLUE])
                qss_dark = stylesheet(PALETTES[DARK])
                qss_light = stylesheet(PALETTES[LIGHT])
                self.assertIn("QPushButton#GraphModeTab", qss_blue)
                self.assertIn("QFrame#GraphFilterPopover", qss_blue)
                self.assertIn("#243B5C", qss_blue)
                self.assertIn("#20242D", qss_dark)
                self.assertIn("#FAF9F5", qss_light)

                for theme_key in (LIGHT, DARK, BLUE):
                    view.apply_theme(PALETTES[theme_key])

                # Popover de filtros contém Depth, Orphans, Unresolved e Pin
                view.show()
                view._toggle_filters_popover()
                self.assertTrue(view._filters_popover.isVisible())
                self.assertIs(view._orphans_btn.parentWidget(), view._filters_popover)
                self.assertIs(view._unresolved_btn.parentWidget(), view._filters_popover)
                self.assertIs(view._lock_btn.parentWidget(), view._filters_popover)
                self.assertIs(view._depth_wrap.parentWidget(), view._filters_popover)
                view._toggle_filters_popover()
                self.assertFalse(view._filters_popover.isVisible())

                # Nó isolado em Local Graph exibe dica discreta
                view.set_center_node("Orfa.md")
                self.assertFalse(view._isolated_hint_label.isHidden())
                view.set_center_node("A.md")
                self.assertTrue(view._isolated_hint_label.isHidden())

                # Retranslate en / pt_BR (Fit agora é ícone discreto com tooltip)
                i18n.set_language("en")
                view.retranslate_ui()
                self.assertEqual(view._fit_btn.text(), "")
                self.assertIn("Fit", view._fit_btn.toolTip())
                self.assertEqual(view._orphans_btn.text(), "Orphans")
                self.assertIn("No links yet", view._isolated_hint_label.text())

                i18n.set_language("pt_BR")
                view.retranslate_ui()
                self.assertEqual(view._fit_btn.text(), "")
                self.assertIn("Ajustar", view._fit_btn.toolTip())
                self.assertEqual(view._orphans_btn.text(), "Órfãos")
                self.assertIn("Sem conexões ainda", view._isolated_hint_label.text())

                # Modo preview compacto
                mini = GraphView(preview=True)
                expanded = [False]
                sided = [False]
                mini.expandToTabRequested.connect(lambda: expanded.__setitem__(0, True))
                mini.expandToSideRequested.connect(lambda: sided.__setitem__(0, True))
                mini.set_index(idx)
                mini.set_center_node("A.md")
                mini._expand_tab_btn.click()
                mini._expand_side_btn.click()
                self.assertTrue(expanded[0])
                self.assertTrue(sided[0])
                self.assertEqual(mini.mode, MODE_LOCAL)

                view.close()
                view.deleteLater()
                mini.close()
                mini.deleteLater()
        finally:
            i18n.set_language(prev_lang)

    def test_backlinks_panel_splitter_mini_graph_geometry_and_themes(self) -> None:
        from mdnotes.backlinks_panel import BacklinksPanel

        with tempfile.TemporaryDirectory() as tmp:
            idx = self._build_vault(Path(tmp).resolve())
            panel = BacklinksPanel()
            panel.resize(280, 640)
            panel.show()
            panel.set_document("A.md", idx)
            self._app.processEvents()

            try:
                # Proporção equilibrada via QSplitter vertical e mini grafo sem corte
                self.assertEqual(panel.splitter.count(), 2)
                self.assertGreaterEqual(panel.mini_graph.minimumHeight(), 220)
                self.assertGreater(panel.mini_graph.maximumHeight(), 220)
                self.assertGreaterEqual(panel.mini_graph.height(), 220)

                # Verifica estilos flat nos 3 temas (Azul-ardósia distinto do Escuro)
                for theme_key in (LIGHT, DARK, BLUE):
                    p = PALETTES[theme_key]
                    panel.apply_theme(p)
                    qss = stylesheet(p)
                    self.assertIn("QSplitter#BacklinksSplitter::handle", qss)
                    self.assertIn("QFrame#ConnectionsItemCard", qss)
                self.assertIn("rgba(255, 255, 255, 0.08)", stylesheet(PALETTES[BLUE]))
                self.assertIn("rgba(255, 255, 255, 0.055)", stylesheet(PALETTES[DARK]))
                self.assertIn("rgba(24, 26, 31, 0.055)", stylesheet(PALETTES[LIGHT]))
            finally:
                panel.close()
                panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
