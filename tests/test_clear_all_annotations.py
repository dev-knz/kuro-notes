"""Testes unitários da operação reversível Limpar todas as anotações (Commit 3)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from mdnotes import storage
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


def _make_sample_pdf(path: Path, page_count: int = 2) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for i in range(page_count):
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 100), f"Sample PDF page {i + 1}")
    doc.save(str(path))
    doc.close()
    return path.read_bytes()


class TestClearAllAnnotations(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _make_view(self) -> DrawingView:
        view = DrawingView(use_opengl=False)
        view.apply_theme(PALETTES[LIGHT])
        view.resize(960, 680)
        view.show()
        self._app.processEvents()
        return view

    def test_clear_multipage_pdf_preserves_original_pdf_and_is_single_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pdf_path = (root / "apostila.pdf").resolve()
            orig_bytes = _make_sample_pdf(pdf_path, page_count=2)
            sidecar = storage.pdf_annotation_path(pdf_path).resolve()

            st1 = Stroke(
                id=new_stroke_id(),
                color="#111111",
                width=3.0,
                highlighter=False,
                points=[(40.0, 60.0, 0.5), (140.0, 60.0, 0.5)],
            )
            st2 = Stroke(
                id=new_stroke_id(),
                color="#2563eb",
                width=3.0,
                highlighter=False,
                points=[(50.0, 80.0, 0.5), (150.0, 80.0, 0.5)],
            )
            tp1 = OcclusionTape(id="t_p1", p0=(40.0, 120.0), p1=(200.0, 120.0))
            tp3 = OcclusionTape(id="t_p3", p0=(60.0, 140.0), p1=(220.0, 140.0))

            p1 = DrawingPage(
                page_id="pdf-0",
                type=PAGE_TYPE_PDF,
                pdf_path=pdf_path.name,
                pdf_page_index=0,
                strokes=[st1],
                tapes=[tp1],
            )
            p2 = DrawingPage(
                page_id="pdf-1",
                type=PAGE_TYPE_PDF,
                pdf_path=pdf_path.name,
                pdf_page_index=1,
                strokes=[st2],
            )
            p3 = DrawingPage(
                page_id="blank-extra",
                type=PAGE_TYPE_BLANK,
                tapes=[tp3],
            )
            storage.write_note(sidecar, dumps_document(pages=[p1, p2, p3], base_dir=root))

            view = self._make_view()
            try:
                view.load_file(sidecar)
                view.toggle_nav_drawer(True)
                self._app.processEvents()

                self.assertEqual(view.canvas.page_count, 3)
                self.assertEqual(len(view.canvas.strokes()), 2)
                self.assertEqual(view.canvas.tape_count, 2)
                # Drawer de miniaturas mostra páginas anotadas antes da limpeza
                self.assertTrue(all(info.has_annotations for info in view.pdf_nav_drawer._pages))

                res = view.clear_all_annotations()
                self._app.processEvents()

                self.assertTrue(res.has_changes)
                self.assertEqual(res.pages_affected, 3)
                self.assertEqual(res.strokes_removed, 2)
                self.assertEqual(res.tapes_removed, 2)
                self.assertEqual(res.images_removed, 0)

                # Todas as páginas (PDF + em branco) e o PDF original permanecem intactos
                self.assertEqual(view.canvas.page_count, 3)
                self.assertEqual(len(view.canvas.strokes()), 0)
                self.assertEqual(view.canvas.tape_count, 0)
                self.assertTrue(pdf_path.is_file())
                self.assertEqual(pdf_path.read_bytes(), orig_bytes)
                self.assertTrue(view.is_dirty)
                # Miniaturas atualizadas sem marcador de anotação
                self.assertTrue(all(not info.has_annotations for info in view.pdf_nav_drawer._pages))

                # 1 único Undo restaura tudo exatamente como estava
                self.assertEqual(view._undo.count(), 1)
                view._undo.undo()
                self._app.processEvents()
                self.assertEqual(len(view.canvas.strokes()), 2)
                self.assertEqual(view.canvas.tape_count, 2)
                self.assertEqual(view.canvas.page_stroke_count("pdf-0"), 1)
                self.assertEqual(view.canvas.page_stroke_count("pdf-1"), 1)
                self.assertEqual(view.canvas.page_tape_count("pdf-0"), 1)
                self.assertEqual(view.canvas.page_tape_count("blank-extra"), 1)
                self.assertTrue(all(info.has_annotations for info in view.pdf_nav_drawer._pages))

                # Redo limpa novamente
                view._undo.redo()
                self._app.processEvents()
                self.assertEqual(len(view.canvas.strokes()), 0)
                self.assertEqual(view.canvas.tape_count, 0)
            finally:
                view.close()
                view.deleteLater()

    def test_clear_taedraw_notebook_include_images_flag_and_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            assets = root / "assets"
            assets.mkdir()
            img_file = (assets / "pic.png").resolve()
            qimg = QImage(32, 32, QImage.Format.Format_ARGB32)
            qimg.fill(0xFF336699)
            qimg.save(str(img_file), "PNG")

            nb_path = (root / "caderno.taedraw").resolve()
            st = Stroke(
                id=new_stroke_id(),
                color="#111111",
                width=2.5,
                highlighter=False,
                points=[(20.0, 20.0, 0.5), (90.0, 90.0, 0.5)],
            )
            img = DrawingImage(
                id=new_image_id(),
                src="assets/pic.png",
                x=40.0,
                y=40.0,
                width=64.0,
                height=64.0,
            )
            p1 = DrawingPage(page_id="p1", type=PAGE_TYPE_BLANK, strokes=[st], images=[img])
            p2 = DrawingPage(page_id="p2", type=PAGE_TYPE_BLANK)
            nb_path.write_text(dumps_document(pages=[p1, p2], base_dir=root), encoding="utf-8")

            view = self._make_view()
            try:
                view.load_file(nb_path)
                # Guard: somente leitura não altera nada
                view.set_read_only(True)
                res_ro = view.clear_all_annotations(include_images=True)
                self.assertFalse(res_ro.has_changes)
                self.assertEqual(len(view.canvas.strokes()), 1)
                self.assertEqual(len(view.canvas.images()), 1)
                self.assertFalse(view.is_dirty)
                view.set_read_only(False)

                # Default (include_images=False) preserva a imagem colada
                res1 = view.clear_all_annotations(include_images=False)
                self.assertEqual(res1.strokes_removed, 1)
                self.assertEqual(res1.images_removed, 0)
                self.assertEqual(len(view.canvas.strokes()), 0)
                self.assertEqual(len(view.canvas.images()), 1)

                # Guard: chamar novamente sem include_images é no-op
                undo_before = view._undo.count()
                res_empty = view.clear_all_annotations(include_images=False)
                self.assertFalse(res_empty.has_changes)
                self.assertEqual(view._undo.count(), undo_before)

                # Com include_images=True remove a imagem e Undo restaura
                res2 = view.clear_all_annotations(include_images=True)
                self.assertEqual(res2.images_removed, 1)
                self.assertEqual(len(view.canvas.images()), 0)

                view._undo.undo()
                self.assertEqual(len(view.canvas.images()), 1)
                self.assertEqual(view.canvas.page_count, 2)
            finally:
                view.close()
                view.deleteLater()


if __name__ == "__main__":
    unittest.main()
