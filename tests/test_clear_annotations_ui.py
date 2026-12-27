"""Testes unitários da UI de Limpar todas as anotações, diálogo localizado e Command Palette (Commit 6)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, storage
from mdnotes.drawing.tape import OcclusionTape
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import (
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    DrawingImage,
    DrawingPage,
    Stroke,
    dumps_document,
    new_image_id,
    new_stroke_id,
)
from mdnotes.theme import LIGHT, PALETTES
from mdnotes.window import MainWindow


def _make_sample_pdf(path: Path) -> None:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "PDF test")
    doc.save(str(path))
    doc.close()


class TestClearAllAnnotationsUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        i18n.set_language("en")

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)

    def _make_view(self) -> DrawingView:
        view = DrawingView(use_opengl=False)
        view.apply_theme(PALETTES[LIGHT])
        view.resize(960, 680)
        view.show()
        self._app.processEvents()
        return view

    def test_action_enabled_state_empty_populated_readonly_and_retranslate(self) -> None:
        view = self._make_view()
        try:
            # Documento vazio -> desabilitado
            view._sync_clear_annotations_actions()
            self.assertFalse(view.pdf_nav_drawer.clear_all_annotations_action.isEnabled())
            self.assertFalse(view.page_popover.clear_annotations_btn.isEnabled())

            # Populado -> habilitado
            view.canvas.add_tape(OcclusionTape(id="t1", p0=(40.0, 80.0), p1=(180.0, 80.0)))
            view._sync_clear_annotations_actions()
            self.assertTrue(view.pdf_nav_drawer.clear_all_annotations_action.isEnabled())
            self.assertTrue(view.page_popover.clear_annotations_btn.isEnabled())

            # Somente leitura -> desabilitado
            view.set_read_only(True)
            self.assertFalse(view.pdf_nav_drawer.clear_all_annotations_action.isEnabled())
            self.assertFalse(view.page_popover.clear_annotations_btn.isEnabled())
            view.set_read_only(False)
            self.assertTrue(view.pdf_nav_drawer.clear_all_annotations_action.isEnabled())

            # Tradução ao vivo
            i18n.set_language("en")
            view.retranslate_ui()
            self.assertEqual(
                view.pdf_nav_drawer.clear_all_annotations_action.text(),
                "Clear all annotations...",
            )
            self.assertEqual(
                view.page_popover.clear_annotations_btn.text(),
                "Clear all annotations...",
            )
            i18n.set_language("pt_BR")
            view.retranslate_ui()
            self.assertEqual(
                view.pdf_nav_drawer.clear_all_annotations_action.text(),
                "Limpar todas as anotações...",
            )
            self.assertEqual(
                view.page_popover.clear_annotations_btn.text(),
                "Limpar todas as anotações...",
            )
        finally:
            view.close()
            view.deleteLater()

    def test_confirmation_dialog_localized_en_pt_br_for_pdf_and_notebook_with_images_checkbox(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pdf_path = (root / "doc.pdf").resolve()
            _make_sample_pdf(pdf_path)
            sidecar = storage.pdf_annotation_path(pdf_path).resolve()

            assets = root / "assets"
            assets.mkdir()
            img_file = (assets / "img.png").resolve()
            qimg = QImage(24, 24, QImage.Format.Format_ARGB32)
            qimg.fill(0xFF4488AA)
            qimg.save(str(img_file), "PNG")

            st = Stroke(
                id=new_stroke_id(),
                color="#111111",
                width=2.5,
                highlighter=False,
                points=[(20.0, 20.0, 0.5), (90.0, 90.0, 0.5)],
            )
            tp = OcclusionTape(id="t1", p0=(40.0, 120.0), p1=(200.0, 120.0))
            im = DrawingImage(
                id=new_image_id(),
                src="assets/img.png",
                x=40.0,
                y=40.0,
                width=48.0,
                height=48.0,
            )
            page = DrawingPage(
                page_id="pdf-0",
                type=PAGE_TYPE_PDF,
                pdf_path=pdf_path.name,
                pdf_page_index=0,
                strokes=[st],
                tapes=[tp],
                images=[im],
            )
            storage.write_note(sidecar, dumps_document(pages=[page], base_dir=root))

            view = self._make_view()
            try:
                view.load_file(sidecar)
                s_no = view.annotation_summary(include_images=False)
                s_yes = view.annotation_summary(include_images=True)

                # EN para PDF
                i18n.set_language("en")
                box, clear_btn, cancel_btn, cb = view._build_clear_annotations_dialog(s_no, s_yes)
                self.assertEqual(box.windowTitle(), "Clear all PDF annotations?")
                self.assertIn("original PDF", box.informativeText())
                self.assertIn("Ctrl+Z", box.informativeText())
                self.assertIn("1 stroke(s)", box.informativeText())
                self.assertIn("1 occlusion tape(s)", box.informativeText())
                self.assertEqual(clear_btn.text(), "Clear")
                self.assertEqual(cancel_btn.text(), "Cancel")
                self.assertIsNotNone(cb)
                self.assertFalse(cb.isChecked())
                self.assertIn("pasted image(s)", cb.text())
                box.deleteLater()

                # PT-BR para PDF
                i18n.set_language("pt_BR")
                box_pt, clear_pt, cancel_pt, cb_pt = view._build_clear_annotations_dialog(s_no, s_yes)
                self.assertEqual(box_pt.windowTitle(), "Limpar todas as anotações do PDF?")
                self.assertIn("PDF original", box_pt.informativeText())
                self.assertIn("Ctrl+Z", box_pt.informativeText())
                self.assertEqual(clear_pt.text(), "Limpar")
                self.assertEqual(cancel_pt.text(), "Cancelar")
                self.assertIsNotNone(cb_pt)
                self.assertFalse(cb_pt.isChecked())
                box_pt.deleteLater()
            finally:
                view.close()
                view.deleteLater()

    def test_end_to_end_cancel_confirm_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            nb = (root / "caderno.taedraw").resolve()
            st = Stroke(
                id=new_stroke_id(),
                color="#111111",
                width=2.5,
                highlighter=False,
                points=[(20.0, 20.0, 0.5), (90.0, 90.0, 0.5)],
            )
            tp = OcclusionTape(id="t1", p0=(40.0, 120.0), p1=(200.0, 120.0))
            nb.write_text(
                dumps_document(pages=[DrawingPage(page_id="p1", type=PAGE_TYPE_BLANK, strokes=[st], tapes=[tp])]),
                encoding="utf-8",
            )

            view = self._make_view()
            try:
                view.load_file(nb)

                orig_build = view._build_clear_annotations_dialog

                def _build_returning_cancel(s_no, s_yes):
                    b, cb_clear, cb_cancel, chk = orig_build(s_no, s_yes)
                    b.exec = lambda: 0  # type: ignore[method-assign]
                    b.clickedButton = lambda: cb_cancel  # type: ignore[method-assign]
                    return b, cb_clear, cb_cancel, chk

                with mock.patch.object(
                    view, "_build_clear_annotations_dialog", side_effect=_build_returning_cancel
                ):
                    res_cancel = view.confirm_and_clear_all_annotations()
                self.assertFalse(res_cancel.has_changes)
                self.assertEqual(len(view.canvas.strokes()), 1)
                self.assertEqual(view.canvas.tape_count, 1)

                # Confirmar limpa tudo e Undo restaura
                def _build_returning_clear(s_no, s_yes):
                    b, cb_clear, cb_cancel, chk = orig_build(s_no, s_yes)
                    b.exec = lambda: 0  # type: ignore[method-assign]
                    b.clickedButton = lambda: cb_clear  # type: ignore[method-assign]
                    return b, cb_clear, cb_cancel, chk

                with mock.patch.object(
                    view, "_build_clear_annotations_dialog", side_effect=_build_returning_clear
                ):
                    res_ok = view.confirm_and_clear_all_annotations()
                self.assertTrue(res_ok.has_changes)
                self.assertEqual(len(view.canvas.strokes()), 0)
                self.assertEqual(view.canvas.tape_count, 0)

                view._undo.undo()
                self.assertEqual(len(view.canvas.strokes()), 1)
                self.assertEqual(view.canvas.tape_count, 1)
            finally:
                view.close()
                view.deleteLater()

    def test_command_palette_exposes_clear_all_annotations_only_when_editable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            nb = (root / "notas.taedraw").resolve()
            nb.write_text(dumps_document(), encoding="utf-8")
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)

            win = MainWindow(settings=settings)
            try:
                win.resize(1100, 720)
                win.show()
                win.open_note(nb)
                self._app.processEvents()

                cmds = {c.command_id: c for c in win._build_palette_commands()}
                self.assertIn("draw.clear_all_annotations", cmds)

                win._active_drawing_view().set_read_only(True)
                cmds_ro = {c.command_id: c for c in win._build_palette_commands()}
                self.assertNotIn("draw.clear_all_annotations", cmds_ro)
            finally:
                win.close()
                win.deleteLater()


if __name__ == "__main__":
    unittest.main()
