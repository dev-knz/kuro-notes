"""Testes unitários do motor de índice de links, backlinks e tags (Commit 1)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mdnotes import storage
from mdnotes.drawing_model import dumps_document
from mdnotes.link_index import (
    NODE_TYPE_DRAWING,
    NODE_TYPE_NOTE,
    NODE_TYPE_PDF,
    NODE_TYPE_UNRESOLVED,
    LinkIndex,
    parse_markdown_links_and_tags,
)


class TestMarkdownLinksAndTagsParser(unittest.TestCase):
    def test_wikilinks_alias_section_subfolder_and_ignore_code(self) -> None:
        md = """---
tags: [estudo, "Lei8112/Art1", "#ufms"]
---
# Título Principal

Veja [[Resumo Geral]] e [[Pasta/Aula 1#Introdução|Primeira Aula]].
Também aponta para [PDF](apostila.pdf#p=2) e [externo](https://example.com#frag).
Tag inline: #direito e #ufms/2026 mas não color: #fff nem #d9ccb4 nem #123456.
Inline code: `[[Ignorado]] #naotag`

```python
# comentário não é tag
x = "[[TambemIgnorado]] #falso"
```

Texto final com [[Nota Inexistente]] e #revisao.
"""
        links, tags = parse_markdown_links_and_tags(md)

        targets = [lk.raw_target for lk in links]
        self.assertEqual(
            targets,
            ["Resumo Geral", "Pasta/Aula 1", "apostila.pdf", "Nota Inexistente"],
        )
        self.assertEqual(links[1].section, "Introdução")
        self.assertEqual(links[1].alias, "Primeira Aula")
        self.assertEqual(links[2].section, "p=2")
        self.assertEqual(links[2].kind, "markdown")

        # Tags: frontmatter + inline, sem headings, sem hex, sem URLs, sem code blocks
        self.assertEqual(
            set(tags),
            {"estudo", "lei8112/art1", "ufms", "direito", "ufms/2026", "revisao"},
        )

    def test_frontmatter_block_list_tags(self) -> None:
        md = """---
title: Teste
tags:
  - fisica
  - mecanica/cinematica
---
Corpo sem tags inline.
"""
        _links, tags = parse_markdown_links_and_tags(md)
        self.assertEqual(tags, ("fisica", "mecanica/cinematica"))


class TestLinkIndexVault(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, text: str) -> Path:
        p = (self.root / rel).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_resolution_pdf_drawing_sidecar_exclusion_and_backlinks(self) -> None:
        n_a = self._write(
            "A.md",
            "Link para [[b]] (case-insensitive), [[Apostila.pdf]], [[Quadro.taedraw]] e [[Faltando]].\n#tag1\n",
        )
        n_b = self._write("sub/B.md", "Volta para [[A]] e vai para [[C]].\n#tag1 #tag2\n")
        n_c = self._write("C.md", "Folha final.\n")
        self._write("Orfao.md", "Sem conexões.\n")

        pdf = (self.root / "Apostila.pdf").resolve()
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        # Sidecar de PDF DEVE ser excluído do índice, do grafo e do autocomplete
        sidecar = storage.pdf_annotation_path(pdf)
        sidecar.write_text(dumps_document(), encoding="utf-8")

        drawing = (self.root / "Quadro.taedraw").resolve()
        drawing.write_text(dumps_document(), encoding="utf-8")

        idx = LinkIndex(self.root)

        # Sidecar excluído
        self.assertIsNone(idx.node_id_for_path(sidecar))
        autocomplete_ids = {t["id"] for t in idx.all_linkable_targets()}
        self.assertNotIn(sidecar.name, autocomplete_ids)
        self.assertIn("Apostila.pdf", autocomplete_ids)
        self.assertIn("Quadro.taedraw", autocomplete_ids)

        id_a = idx.node_id_for_path(n_a)
        id_b = idx.node_id_for_path(n_b)
        id_c = idx.node_id_for_path(n_c)
        id_pdf = idx.node_id_for_path(pdf)
        id_draw = idx.node_id_for_path(drawing)
        self.assertEqual(id_a, "A.md")
        self.assertEqual(id_b, "sub/B.md")
        self.assertEqual(idx.get_node(id_pdf).node_type, NODE_TYPE_PDF)
        self.assertEqual(idx.get_node(id_draw).node_type, NODE_TYPE_DRAWING)
        self.assertEqual(idx.get_node(id_a).node_type, NODE_TYPE_NOTE)

        # Outgoing de A
        out_a = idx.outgoing(id_a)
        self.assertEqual(len(out_a), 4)
        self.assertEqual(out_a[0].target_id, id_b)
        self.assertTrue(out_a[0].resolved)
        self.assertEqual(out_a[1].target_id, id_pdf)
        self.assertEqual(out_a[2].target_id, id_draw)
        self.assertFalse(out_a[3].resolved)
        self.assertEqual(out_a[3].node_type, NODE_TYPE_UNRESOLVED)

        # Backlinks de B com snippet
        bl_b = idx.backlinks(id_b)
        self.assertEqual(len(bl_b), 1)
        self.assertEqual(bl_b[0].source_id, id_a)
        self.assertEqual(bl_b[0].source_path.resolve(), n_a)
        self.assertEqual(bl_b[0].line_number, 1)
        self.assertIn("[[b]]", bl_b[0].snippet)

        # Tags e contagens
        self.assertEqual(dict(idx.all_tags()), {"tag1": 2, "tag2": 1})
        self.assertEqual(len(idx.notes_with_tag("tag1")), 2)

        # Grafo local profundidade 1 vs 2
        g1 = idx.local_subgraph(id_a, depth=1, include_unresolved=True)
        g1_ids = {n.node_id for n in g1.nodes}
        self.assertIn(id_a, g1_ids)
        self.assertIn(id_b, g1_ids)
        self.assertNotIn(id_c, g1_ids)  # C está a distância 2 de A

        g2 = idx.local_subgraph(id_a, depth=2, include_unresolved=False)
        g2_ids = {n.node_id for n in g2.nodes}
        self.assertIn(id_c, g2_ids)
        self.assertTrue(all(n.node_type != NODE_TYPE_UNRESOLVED for n in g2.nodes))

        # Grafo global com e sem órfãos
        gg_all = idx.global_graph(include_orphans=True)
        self.assertIn("Orfao.md", {n.node_id for n in gg_all.nodes})
        gg_no_orphans = idx.global_graph(include_orphans=False)
        self.assertNotIn("Orfao.md", {n.node_id for n in gg_no_orphans.nodes})

    def test_incremental_update_rename_move_and_delete(self) -> None:
        n1 = self._write("Origem.md", "Aponta para [[Destino]].\n")
        n2 = self._write("Destino.md", "Conteúdo.\n")
        idx = LinkIndex(self.root)
        self.assertTrue(idx.outgoing("Origem.md")[0].resolved)

        # Renomear Destino -> Destino2 quebra link até Origem ser atualizada
        n2_new = (self.root / "Destino2.md").resolve()
        n2.rename(n2_new)
        idx.rename_or_move(n2, n2_new)
        self.assertFalse(idx.outgoing("Origem.md")[0].resolved)

        # Atualizar Origem com novo link resolve novamente
        n1.write_text("Agora aponta para [[Destino2]].\n", encoding="utf-8")
        idx.update_file(n1)
        self.assertTrue(idx.outgoing("Origem.md")[0].resolved)
        self.assertEqual(idx.outgoing("Origem.md")[0].target_id, "Destino2.md")

        # Remover Destino2 volta a ser unresolved
        n2_new.unlink()
        idx.remove_file(n2_new)
        self.assertFalse(idx.outgoing("Origem.md")[0].resolved)

    def test_leading_digits_underscores_and_escaped_punctuation_in_wikilinks(self) -> None:
        (self.root / "93_-Resolucao.pdf").write_bytes(b"%PDF-1.4\n")
        self._write("01_introducao.md", "Introdução\n")
        self._write("2026-12-27 nota.md", "Diário\n")
        self._write(
            "Indice.md",
            (
                "[[93_-Resolucao.pdf]] fr\n"
                "[[93\\_-Resolucao.pdf]]\n"
                "[[01_introducao]]\n"
                "[[01\\_introducao]]\n"
                "[[2026-12-27 nota]]\n"
                "[[99_-Faltando.pdf]]\n"
            ),
        )
        idx = LinkIndex(self.root)
        outgoing = idx.outgoing("Indice.md")
        resolved_ids = [e.target_id for e in outgoing if e.resolved]
        self.assertEqual(resolved_ids.count("93_-Resolucao.pdf"), 2)
        self.assertEqual(resolved_ids.count("01_introducao.md"), 2)
        self.assertIn("2026-12-27 nota.md", resolved_ids)

        unresolved = [e for e in outgoing if not e.resolved]
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0].target_title, "99_-Faltando.pdf")


if __name__ == "__main__":
    unittest.main()
