"""Testes de paridade en / pt_BR para Fita de Oclusão e Limpar todas as anotações (Commit 4)."""

from __future__ import annotations

import unittest

from mdnotes import i18n

NEW_KEYS: tuple[str, ...] = (
    "draw.tool.tape",
    "draw.tape.size_small",
    "draw.tape.size_medium",
    "draw.tape.size_large",
    "draw.tape.color_sand",
    "draw.tape.color_slate",
    "draw.tape.color_blue",
    "draw.tape.color_sage",
    "draw.tape.color_amber",
    "draw.tape.color_custom",
    "draw.tape.reveal_all",
    "draw.tape.hide_all",
    "palette.cmd.tool_tape",
    "palette.cmd.tape_reveal_all",
    "palette.cmd.tape_hide_all",
    "palette.cmd.clear_all_annotations",
    "draw.action.page_actions",
    "draw.action.delete_current_page",
    "draw.action.clear_all_annotations",
    "draw.action.clear_all_annotations_empty",
    "draw.action.clear_all_annotations_readonly",
    "dialog.clear_annotations.title_pdf",
    "dialog.clear_annotations.title_notebook",
    "dialog.clear_annotations.body_pdf",
    "dialog.clear_annotations.body_notebook",
    "dialog.clear_annotations.count_strokes",
    "dialog.clear_annotations.count_tapes",
    "dialog.clear_annotations.count_images",
    "dialog.clear_annotations.include_images",
    "dialog.clear_annotations.empty_title",
    "dialog.clear_annotations.empty_body",
    "dialog.clear_annotations.btn_clear",
    "dialog.clear_annotations.btn_cancel",
)


class TestTapeAndClearI18n(unittest.TestCase):
    def test_full_key_parity_between_en_and_pt_br(self) -> None:
        en_keys = set(i18n.TRANSLATIONS["en"].keys())
        pt_keys = set(i18n.TRANSLATIONS["pt_BR"].keys())
        self.assertEqual(en_keys, pt_keys)
        for key in NEW_KEYS:
            self.assertIn(key, en_keys)
            self.assertIn(key, pt_keys)
            self.assertTrue(i18n.TRANSLATIONS["en"][key].strip())
            self.assertTrue(i18n.TRANSLATIONS["pt_BR"][key].strip())

    def test_no_pt_br_leaks_in_en_translations(self) -> None:
        pt_markers = ("Fita", "Limpar", "Cancelar", "anotações", "página", "caderno", "Ocultar", "Mostrar")
        for key in NEW_KEYS:
            en_val = i18n.TRANSLATIONS["en"][key]
            for marker in pt_markers:
                self.assertNotIn(marker, en_val, f"Vazamento PT-BR '{marker}' em en['{key}']: {en_val}")


if __name__ == "__main__":
    unittest.main()
