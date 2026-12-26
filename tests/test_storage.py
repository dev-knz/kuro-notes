"""Testes unitários completos para mdnotes.storage."""

from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path

from mdnotes import storage

# PNG 1x1 transparente válido em base64
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_TINY_DATA_URL = f"data:image/png;base64,{_TINY_PNG_B64}"


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        storage.clear_search_cache()

    def tearDown(self) -> None:
        storage.clear_search_cache()
        self._tmp.cleanup()

    def test_validate_name_rules(self) -> None:
        self.assertEqual(storage.validate_name("  Minha Nota.md "), "Minha Nota")
        self.assertEqual(storage.validate_name("Projetos", is_dir=True), "Projetos")

        with self.assertRaises(storage.NoteError):
            storage.validate_name("   ")
        with self.assertRaises(storage.NoteError):
            storage.validate_name(".oculta")
        with self.assertRaises(storage.NoteError):
            storage.validate_name("assets", is_dir=True)
        with self.assertRaises(storage.NoteError):
            storage.validate_name("invalido/nome")
        with self.assertRaises(storage.NoteError):
            storage.validate_name("a" * 205)

    def test_create_note_and_subfolder_unique_numbering(self) -> None:
        from mdnotes import i18n

        prev_lang = i18n.get_language()
        try:
            en_dir = self.root / "en_ws"
            en_dir.mkdir()
            i18n.set_language(i18n.LANG_EN)
            n1 = storage.create_note(en_dir)
            n2 = storage.create_note(en_dir)
            self.assertEqual(n1.name, "Untitled.md")
            self.assertEqual(n2.name, "Untitled 2.md")
            d1 = storage.create_subfolder(en_dir)
            d2 = storage.create_subfolder(en_dir)
            self.assertEqual(d1.name, "New folder")
            self.assertEqual(d2.name, "New folder 2")
            dr1 = storage.create_drawing(en_dir)
            dr2 = storage.create_drawing(en_dir)
            self.assertEqual(dr1.name, "Untitled drawing.taedraw")
            self.assertEqual(dr2.name, "Untitled drawing 2.taedraw")
            inf1 = storage.create_drawing(en_dir, mode="infinite")
            inf2 = storage.create_drawing(en_dir, mode="infinite")
            self.assertEqual(inf1.name, "Infinite board.taedraw")
            self.assertEqual(inf2.name, "Infinite board 2.taedraw")

            pt_dir = self.root / "pt_ws"
            pt_dir.mkdir()
            i18n.set_language(i18n.LANG_PT_BR)
            pn1 = storage.create_note(pt_dir)
            pn2 = storage.create_note(pt_dir)
            self.assertEqual(pn1.name, "Sem título.md")
            self.assertEqual(pn2.name, "Sem título 2.md")
            pd1 = storage.create_subfolder(pt_dir)
            pd2 = storage.create_subfolder(pt_dir)
            self.assertEqual(pd1.name, "Nova pasta")
            self.assertEqual(pd2.name, "Nova pasta 2")
            pdr1 = storage.create_drawing(pt_dir)
            pdr2 = storage.create_drawing(pt_dir)
            self.assertEqual(pdr1.name, "Desenho sem título.taedraw")
            self.assertEqual(pdr2.name, "Desenho sem título 2.taedraw")
            pinf1 = storage.create_drawing(pt_dir, mode="infinite")
            pinf2 = storage.create_drawing(pt_dir, mode="infinite")
            self.assertEqual(pinf1.name, "Quadro infinito.taedraw")
            self.assertEqual(pinf2.name, "Quadro infinito 2.taedraw")
        finally:
            i18n.set_language(prev_lang)

    def test_write_and_read_note_atomic(self) -> None:
        note = storage.create_note(self.root, " Ideias ")
        self.assertTrue(storage.write_note(note, "# Olá Mundo\n"))
        self.assertEqual(storage.read_note(note), "# Olá Mundo\n")
        # Gravar o mesmo conteúdo deve retornar False sem reescrever
        self.assertFalse(storage.write_note(note, "# Olá Mundo\n"))

    def test_natural_and_pinned_sorting(self) -> None:
        n10 = storage.create_note(self.root, "Nota 10")
        n2 = storage.create_note(self.root, "Nota 2")
        n1 = storage.create_note(self.root, "Nota 1")

        ordered = storage.list_notes(self.root, sort_by="name")
        self.assertEqual(ordered, [n1, n2, n10])

        pinned_order = storage.list_notes(self.root, sort_by="name", pinned={n10})
        self.assertEqual(pinned_order, [n10, n1, n2])

        os.utime(n2, (2000, 2000))
        os.utime(n1, (1000, 1000))
        os.utime(n10, (500, 500))
        recent_order = storage.list_notes(self.root, sort_by="recent")
        self.assertEqual(recent_order, [n2, n1, n10])

    def test_search_notes_with_cache(self) -> None:
        sub = storage.create_subfolder(self.root, "Estudos")
        n1 = storage.create_note(self.root, "Receita")
        n2 = storage.create_note(sub, "Algoritmos")
        storage.write_note(n1, "Bolo de cenoura com chocolate")
        storage.write_note(n2, "Busca binária em grafos e árvores")

        # Busca por conteúdo
        self.assertEqual(storage.search_notes(self.root, "cenoura"), {n1})
        # Busca por caminho relativo / subpasta
        self.assertEqual(storage.search_notes(self.root, "estudos/alg"), {n2})
        # Atualiza conteúdo e verifica invalidação automática do cache
        storage.write_note(n1, "Torta de maçã")
        self.assertEqual(storage.search_notes(self.root, "cenoura"), set())
        self.assertEqual(storage.search_notes(self.root, "maçã"), {n1})

    def test_rename_note_and_collision(self) -> None:
        n1 = storage.create_note(self.root, "Alfa")
        n2 = storage.create_note(self.root, "Beta")

        renamed = storage.rename_note(n1, "Gama")
        self.assertEqual(renamed.name, "Gama.md")
        self.assertTrue(renamed.exists())
        self.assertFalse(n1.exists())

        with self.assertRaises(storage.NoteError):
            storage.rename_note(renamed, "Beta")
        self.assertTrue(n2.exists())

    def test_move_item_and_asset_migration(self) -> None:
        sub = storage.create_subfolder(self.root, "Arquivo")
        rel_img = storage.save_image(self.root, _TINY_DATA_URL, "print.png")
        img_name = Path(rel_img).name
        self.assertTrue((self.root / "assets" / img_name).is_file())

        n1 = storage.create_note(self.root, "Nota com Print")
        storage.write_note(n1, f"Veja a imagem:\n![print]({rel_img})\n")

        moved = storage.move_item(n1, sub)
        self.assertEqual(moved, sub / "Nota com Print.md")
        self.assertTrue(moved.is_file())
        # A imagem deve ter sido migrada para sub/assets/
        self.assertTrue((sub / "assets" / img_name).is_file())
        self.assertFalse((self.root / "assets" / img_name).exists())

    def test_move_item_shared_asset_is_copied(self) -> None:
        sub = storage.create_subfolder(self.root, "Sub")
        rel_img = storage.save_image(self.root, _TINY_DATA_URL, "compartilhada.png")
        img_name = Path(rel_img).name

        n1 = storage.create_note(self.root, "Nota 1")
        n2 = storage.create_note(self.root, "Nota 2")
        storage.write_note(n1, f"![a]({rel_img})")
        storage.write_note(n2, f"![b]({rel_img})")

        storage.move_item(n1, sub)
        # Como n2 ainda usa a imagem na raiz, ambos os diretórios devem tê-la
        self.assertTrue((self.root / "assets" / img_name).is_file())
        self.assertTrue((sub / "assets" / img_name).is_file())

    def test_move_folder_into_itself_raises(self) -> None:
        parent = storage.create_subfolder(self.root, "Pai")
        child = storage.create_subfolder(parent, "Filho")
        with self.assertRaises(storage.NoteError):
            storage.move_item(parent, child)

    def test_clean_orphan_assets(self) -> None:
        used_rel = storage.save_image(self.root, _TINY_DATA_URL, "usada.png")
        orphan_path = self.root / "assets" / "orfa.png"
        orphan_path.write_bytes(base64.b64decode(_TINY_PNG_B64))

        note = storage.create_note(self.root, "Resumo")
        storage.write_note(note, f"Imagem válida: ![ok]({used_rel})")

        removed = storage.clean_orphan_assets(self.root)
        self.assertEqual(removed, [orphan_path])
        self.assertFalse(orphan_path.exists())
        self.assertTrue((self.root / used_rel).is_file())

    def test_save_image_rejects_svg_and_generates_unique_names(self) -> None:
        svg_b64 = base64.b64encode(b"<svg onload=alert(1)></svg>").decode("ascii")
        svg_data_url = f"data:image/svg+xml;base64,{svg_b64}"
        with self.assertRaises(storage.NoteError):
            storage.save_image(self.root, svg_data_url, "evil.svg")
        with self.assertRaises(storage.NoteError):
            storage.save_image_bytes(self.root, b"<svg/>", ext="svg")

        svg_file = self.root / "evil.svg"
        svg_file.write_text("<svg/>", encoding="utf-8")
        with self.assertRaises(storage.NoteError):
            storage.copy_image_file(self.root, svg_file)

        rel_a = storage.save_image_bytes(self.root, b"PNG_BYTES_A", ext="png")
        rel_b = storage.save_image_bytes(self.root, b"PNG_BYTES_B", ext="png")
        self.assertNotEqual(rel_a, rel_b)
        self.assertTrue((self.root / rel_a).is_file())
        self.assertTrue((self.root / rel_b).is_file())

    def test_migrate_note_assets_collision_preserves_both_files(self) -> None:
        sub = storage.create_subfolder(self.root, "Destino")
        root_assets = self.root / "assets"
        sub_assets = sub / "assets"
        root_assets.mkdir(parents=True, exist_ok=True)
        sub_assets.mkdir(parents=True, exist_ok=True)

        bytes_src = b"ORIGINAL_IMAGE_BYTES"
        bytes_existing = b"EXISTING_DIFFERENT_IMAGE_BYTES"
        (root_assets / "foto.png").write_bytes(bytes_src)
        (sub_assets / "foto.png").write_bytes(bytes_existing)

        note = storage.create_note(self.root, "NotaComColisao")
        storage.write_note(note, "Veja ![foto](assets/foto.png)\n")

        moved = storage.move_item(note, sub)
        # O arquivo existente no destino não pode ser sobrescrito
        self.assertEqual((sub_assets / "foto.png").read_bytes(), bytes_existing)
        # O arquivo da nota movida deve ter sido preservado sob nome único e referenciado na nota
        moved_text = storage.read_note(moved)
        self.assertNotIn("assets/foto.png)", moved_text)
        migrated_files = [p for p in sub_assets.iterdir() if p.name != "foto.png"]
        self.assertEqual(len(migrated_files), 1)
        self.assertEqual(migrated_files[0].read_bytes(), bytes_src)
        self.assertIn(f"assets/{migrated_files[0].name}", moved_text)
        self.assertFalse((root_assets / "foto.png").exists())

    def test_clean_orphan_assets_handles_url_encoding_query_fragment_and_backslashes(self) -> None:
        assets = self.root / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        png = base64.b64decode(_TINY_PNG_B64)
        for name in ("minha foto.png", "com_query.png", "com_frag.png", "win_sep.png", "real_orfa.png"):
            (assets / name).write_bytes(png)

        note = storage.create_note(self.root, "Referencias")
        storage.write_note(
            note,
            "\n".join(
                [
                    "![a](assets/minha%20foto.png)",
                    "![b](assets/com_query.png?v=123)",
                    "![c](assets/com_frag.png#topo)",
                    r"![d](assets\win_sep.png)",
                ]
            ),
        )

        orphans = storage.find_orphan_assets(self.root)
        self.assertEqual(orphans, [assets / "real_orfa.png"])
        removed = storage.clean_orphan_assets(self.root)
        self.assertEqual(removed, [assets / "real_orfa.png"])
        for kept in ("minha foto.png", "com_query.png", "com_frag.png", "win_sep.png"):
            self.assertTrue((assets / kept).is_file())


if __name__ == "__main__":
    unittest.main()
