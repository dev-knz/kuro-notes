"""Testes de localização (en / pt_BR) dos diálogos e alertas do Kuro Notes."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, storage
from mdnotes.window import MainWindow


class TestDeleteDialogI18n(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.settings = QSettings(
            str((self.root / "test.ini").resolve()), QSettings.Format.IniFormat
        )
        self.win = MainWindow(settings=self.settings)
        self.win.set_folder(self.root)

    def tearDown(self) -> None:
        self.win.close()
        self._app.processEvents()
        i18n.set_language(self._prev_lang)
        self._tmp.cleanup()

    def test_delete_dialog_all_item_types_in_en_and_pt_br(self) -> None:
        note_path = storage.create_note(self.root, "MyNote").resolve()
        draw_path = storage.create_drawing(self.root, "MySketch").resolve()
        inf_path = storage.create_drawing(self.root, "MyBoard", mode="infinite").resolve()
        folder_path = storage.create_subfolder(self.root, "MyFolder").resolve()

        pdf_plain = (self.root / "PlainDoc.pdf").resolve()
        pdf_plain.write_bytes(b"%PDF-1.4\n%%EOF\n")

        pdf_annotated = (self.root / "AnnotatedDoc.pdf").resolve()
        pdf_annotated.write_bytes(b"%PDF-1.4\n%%EOF\n")
        storage.pdf_annotation_path(pdf_annotated).write_text("{}", encoding="utf-8")

        ebook_path = (self.root / "Book.epub").resolve()
        ebook_path.write_bytes(b"PK")

        generic_path = (self.root / "Extra.txt").resolve()
        generic_path.write_text("hello", encoding="utf-8")

        cases = [
            (
                note_path,
                "Delete note",
                "The note will be moved to the trash.",
                "Excluir nota",
                "A nota será movida para a lixeira.",
            ),
            (
                draw_path,
                "Delete drawing",
                "The drawing will be moved to the trash.",
                "Excluir desenho",
                "O desenho será movido para a lixeira.",
            ),
            (
                inf_path,
                "Delete infinite board",
                "The infinite board will be moved to the trash.",
                "Excluir quadro infinito",
                "O quadro infinito será movido para a lixeira.",
            ),
            (
                folder_path,
                "Delete folder",
                "The folder and all of its contents will be moved to the trash.",
                "Excluir pasta",
                "A pasta e todo o seu conteúdo serão movidos para a lixeira.",
            ),
            (
                pdf_plain,
                "Delete PDF",
                "The PDF will be moved to the trash.",
                "Excluir PDF",
                "O PDF será movido para a lixeira.",
            ),
            (
                pdf_annotated,
                "Delete PDF",
                "The PDF and its annotations will be moved to the trash.",
                "Excluir PDF",
                "O PDF e suas anotações serão movidos para a lixeira.",
            ),
            (
                ebook_path,
                "Delete e-book",
                "The e-book will be moved to the trash.",
                "Excluir e-book",
                "O e-book será movido para a lixeira.",
            ),
            (
                generic_path,
                "Delete item",
                "The item will be moved to the trash.",
                "Excluir item",
                "O item será movido para a lixeira.",
            ),
        ]

        pt_leaks = ("Excluir", "Cancelar", "lixeira", "será movid", "pasta", "desenho")

        for path, en_title, en_info, pt_title, pt_info in cases:
            expected_label = path.name if path.is_dir() else path.stem

            i18n.set_language("en")
            box_en, del_btn_en = self.win._build_delete_dialog(path)
            btn_texts_en = [b.text() for b in box_en.buttons()]
            self.assertEqual(box_en.windowTitle(), en_title)
            self.assertEqual(box_en.text(), f"Delete “{expected_label}”?")
            self.assertEqual(box_en.informativeText(), en_info)
            self.assertEqual(del_btn_en.text(), "Delete")
            self.assertIn("Delete", btn_texts_en)
            self.assertIn("Cancel", btn_texts_en)
            combined_en = " ".join(
                [box_en.windowTitle(), box_en.text(), box_en.informativeText(), *btn_texts_en]
            )
            for leak in pt_leaks:
                self.assertNotIn(leak, combined_en, f"Vazamento PT-BR '{leak}' em {path.name}")
            box_en.deleteLater()

            i18n.set_language("pt_BR")
            box_pt, del_btn_pt = self.win._build_delete_dialog(path)
            btn_texts_pt = [b.text() for b in box_pt.buttons()]
            self.assertEqual(box_pt.windowTitle(), pt_title)
            self.assertEqual(box_pt.text(), f"Excluir “{expected_label}”?")
            self.assertEqual(box_pt.informativeText(), pt_info)
            self.assertEqual(del_btn_pt.text(), "Excluir")
            self.assertIn("Excluir", btn_texts_pt)
            self.assertIn("Cancelar", btn_texts_pt)
            box_pt.deleteLater()

    def test_storage_validation_and_collision_errors_localized(self) -> None:
        n1 = storage.create_note(self.root, "Alpha").resolve()
        n2 = storage.create_note(self.root, "Beta").resolve()
        sub = storage.create_subfolder(self.root, "Sub").resolve()

        i18n.set_language("en")
        with self.assertRaises(storage.NoteError) as ctx_empty:
            storage.validate_name("   ")
        self.assertEqual(str(ctx_empty.exception), "Name cannot be empty.")

        with self.assertRaises(storage.NoteError) as ctx_dup:
            storage.rename_note(n2, "Alpha")
        self.assertIn("note", str(ctx_dup.exception))
        self.assertNotIn("Já existe", str(ctx_dup.exception))

        with self.assertRaises(storage.NoteError) as ctx_self:
            storage.move_item(sub, sub)
        self.assertIn("Cannot move", str(ctx_self.exception))

        i18n.set_language("pt_BR")
        with self.assertRaises(storage.NoteError) as ctx_empty_pt:
            storage.validate_name("   ")
        self.assertEqual(str(ctx_empty_pt.exception), "O nome não pode ficar vazio.")

        with self.assertRaises(storage.NoteError) as ctx_dup_pt:
            storage.rename_note(n2, "Alpha")
        self.assertIn("uma nota", str(ctx_dup_pt.exception))

        self.assertTrue(n1.exists())

    def test_modal_overlay_and_sidebar_context_menu_localized(self) -> None:
        i18n.set_language("en")
        self.win._modal_overlay.open_confirm(
            i18n.tr("dialog.clean_assets.title"),
            i18n.tr("dialog.clean_assets.none"),
            on_confirm=lambda: None,
        )
        self.assertEqual(self.win._modal_overlay.confirm_cancel_btn.text(), "Cancel")
        self.assertEqual(self.win._modal_overlay.confirm_ok_btn.text(), "Confirm")
        self.win._modal_overlay.hide()

        self.win._modal_overlay.open_notice(
            i18n.tr("dialog.clean_assets.title"),
            i18n.tr("dialog.clean_assets.none"),
        )
        self.assertEqual(self.win._modal_overlay.confirm_ok_btn.text(), "Got it")
        self.win._modal_overlay.hide()

        # Sidebar context menu em inglês não vaza termos PT-BR
        from PySide6.QtCore import QPoint

        menu = self.win.sidebar._build_context_menu(QPoint(-10, -10))
        labels = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertIn("New folder", labels)
        self.assertIn("New note", labels)
        for lbl in labels:
            self.assertNotIn("Nova ", lbl)
            self.assertNotIn("Excluir", lbl)

        i18n.set_language("pt_BR")
        self.win._modal_overlay.open_confirm(
            i18n.tr("dialog.clean_assets.title"),
            i18n.tr("dialog.clean_assets.none"),
            on_confirm=lambda: None,
        )
        self.assertEqual(self.win._modal_overlay.confirm_cancel_btn.text(), "Cancelar")
        self.assertEqual(self.win._modal_overlay.confirm_ok_btn.text(), "Confirmar")
        self.win._modal_overlay.hide()

    def test_i18n_en_pt_br_key_parity(self) -> None:
        en_keys = set(i18n.TRANSLATIONS["en"].keys())
        pt_keys = set(i18n.TRANSLATIONS["pt_BR"].keys())
        self.assertEqual(en_keys, pt_keys)


if __name__ == "__main__":
    unittest.main()
