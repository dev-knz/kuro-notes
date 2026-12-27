"""Testes de paridade i18n (en / pt_BR) para wikilinks, backlinks e grafo (Commit 4)."""

from __future__ import annotations

import unittest

from mdnotes import i18n

GRAPH_KEYS = [
    "graph.title",
    "graph.local_title",
    "graph.global_title",
    "graph.tab_local",
    "graph.tab_global",
    "graph.mode.local",
    "graph.mode.global",
    "graph.depth",
    "graph.depth_tooltip",
    "graph.filter_placeholder",
    "graph.toggle.orphans",
    "graph.toggle.orphans_tooltip",
    "graph.toggle.unresolved",
    "graph.toggle.unresolved_tooltip",
    "graph.toggle.lock",
    "graph.toggle.lock_tooltip",
    "graph.action.fit",
    "graph.action.fit_tooltip",
    "graph.action.relayout",
    "graph.action.relayout_tooltip",
    "graph.action.open_tab",
    "graph.action.open_side",
    "graph.empty",
    "graph.empty_filtered",
    "graph.ctx.open",
    "graph.ctx.open_side",
    "graph.ctx.create_note",
    "connections.title",
    "connections.tab_tooltip",
    "connections.section.tags",
    "connections.section.backlinks",
    "connections.section.outgoing",
    "connections.section.local_graph",
    "connections.empty.no_note",
    "connections.empty.tags",
    "connections.empty.backlinks",
    "connections.empty.outgoing",
    "connections.badge.unresolved",
    "connections.count.zero",
    "connections.count.singular",
    "connections.count.plural",
    "connections.footer_tooltip",
    "connections.open_side_tooltip",
    "palette.cmd.graph_local",
    "palette.cmd.graph_global",
    "palette.cmd.graph_side",
    "palette.cmd.toggle_backlinks",
    "palette.cmd.tag_filter",
]


class TestI18nGraph(unittest.TestCase):
    def test_global_en_pt_br_key_parity(self) -> None:
        en_keys = set(i18n.TRANSLATIONS[i18n.LANG_EN].keys())
        pt_keys = set(i18n.TRANSLATIONS[i18n.LANG_PT_BR].keys())
        self.assertEqual(en_keys - pt_keys, set(), "Chaves presentes em en mas ausentes em pt_BR")
        self.assertEqual(pt_keys - en_keys, set(), "Chaves presentes em pt_BR mas ausentes em en")

    def test_graph_keys_present_and_no_pt_br_leaks_in_en(self) -> None:
        pt_markers = (
            "grafo",
            "conexões",
            "órfãos",
            "não criad",
            "profundidade",
            "ajustar",
            "reorganizar",
            "abrir ao lado",
            "criar nota",
            "links de saída",
            "nenhum ",
        )
        for key in GRAPH_KEYS:
            en_val = i18n.tr(key, language=i18n.LANG_EN)
            pt_val = i18n.tr(key, language=i18n.LANG_PT_BR)
            self.assertNotEqual(en_val, key, f"Chave ausente em en: {key}")
            self.assertNotEqual(pt_val, key, f"Chave ausente em pt_BR: {key}")
            self.assertTrue(en_val.strip())
            self.assertTrue(pt_val.strip())
            low = en_val.lower()
            for marker in pt_markers:
                self.assertNotIn(marker, low, f"Possível vazamento PT-BR em en[{key}]: {en_val!r}")

    def test_placeholder_formatting(self) -> None:
        self.assertEqual(i18n.tr("graph.tab_local", language="en", title="Notes"), "Graph · Notes")
        self.assertEqual(i18n.tr("graph.tab_local", language="pt_BR", title="Notas"), "Grafo · Notas")
        self.assertEqual(i18n.tr("connections.count.singular", language="en", count=1), "1 backlink")
        self.assertEqual(i18n.tr("connections.count.plural", language="en", count=3), "3 backlinks")
        self.assertEqual(i18n.tr("palette.cmd.tag_filter", language="pt_BR", tag="ufms"), "Filtrar Grafo por #ufms")


if __name__ == "__main__":
    unittest.main()
