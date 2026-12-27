"""Testes de renderização, interação, borracha, modo escuro e exportação PDF da Fita (Commit 2)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from mdnotes.drawing import (
    TOOL_ERASER,
    TOOL_HAND,
    TOOL_PEN,
    TOOL_SELECT,
    TOOL_TAPE,
    Z_HIGHLIGHTER,
    Z_IMAGE,
    Z_PEN,
    Z_TAPE,
)
from mdnotes.drawing.tape import OcclusionTape
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import Stroke, dumps_document, new_stroke_id
from mdnotes.theme import DARK, LIGHT, PALETTES


class TestTapeInteractionAndRendering(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _make_view(self, theme_key: str = LIGHT) -> DrawingView:
        view = DrawingView(use_opengl=False)
        view.apply_theme(PALETTES[theme_key])
        view.resize(960, 680)
        view.show()
        self._app.processEvents()
        return view

    def test_live_preview_shift_lock_and_atomic_undo_redo(self) -> None:
        view = self._make_view()
        try:
            canvas = view.canvas
            view.set_tool(TOOL_TAPE)
            canvas.set_tape_color("#93b7d6")
            canvas.set_tape_width(24.0)

            # Preview ao vivo não polui Undo nem marca dirty antes de soltar
            canvas.begin_tape_drag(QPointF(100.0, 140.0), lock_axis=True)
            canvas.extend_tape_drag(QPointF(280.0, 155.0), lock_axis=True)
            self.assertTrue(canvas.is_tape_preview_active)
            self.assertEqual(canvas.tape_count, 0)
            self.assertFalse(view._undo.canUndo())
            self.assertFalse(view.is_dirty)

            tape = canvas.end_tape_drag()
            self.assertIsNotNone(tape)
            self.assertFalse(canvas.is_tape_preview_active)
            self.assertEqual(canvas.tape_count, 1)
            self.assertTrue(view._undo.canUndo())
            # Shift travou horizontal: p0.y == p1.y
            self.assertAlmostEqual(tape.p0[1], tape.p1[1], delta=0.5)
            self.assertEqual(tape.color, "#93b7d6")
            self.assertEqual(tape.width, 24.0)
            self.assertFalse(tape.revealed)

            # Undo/Redo atômico
            view._undo.undo()
            self.assertEqual(canvas.tape_count, 0)
            view._undo.redo()
            self.assertEqual(canvas.tape_count, 1)
        finally:
            view.close()
            view.deleteLater()

    def test_click_toggle_in_tape_hand_select_and_readonly_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            doc_path = (root / "tape_toggle.taedraw").resolve()
            doc_path.write_text(dumps_document(), encoding="utf-8")

            view = self._make_view()
            try:
                view.load_file(doc_path)
                canvas = view.canvas
                view.set_tool(TOOL_TAPE)
                canvas.begin_tape_drag(QPointF(100.0, 120.0))
                canvas.extend_tape_drag(QPointF(260.0, 120.0))
                tape = canvas.end_tape_drag()
                self.assertIsNotNone(tape)
                self.assertFalse(tape.revealed)

                # 1) Clique curto no modo Tape alterna revealed -> True
                center_scene = canvas._pages[0].mapToScene(QPointF(180.0, 120.0))
                canvas.begin_tape_drag(center_scene)
                canvas.extend_tape_drag(center_scene + QPointF(2.0, 1.0))
                self.assertIsNone(canvas.end_tape_drag())
                self.assertTrue(canvas.tapes()[0].revealed)

                # 2) Clique no modo Hand alterna revealed -> False
                view.set_tool(TOOL_HAND)
                vp_pt = QPointF(canvas.mapFromScene(center_scene))
                canvas._begin_interaction(vp_pt, 1.0)
                canvas._end_interaction()
                self.assertFalse(canvas.tapes()[0].revealed)

                # 3) Clique no modo Select alterna revealed -> True
                view.set_tool(TOOL_SELECT)
                canvas._begin_interaction(vp_pt, 1.0)
                canvas._end_interaction()
                self.assertTrue(canvas.tapes()[0].revealed)

                # Salva e limpa estado dirty
                self.assertTrue(view.save_async())
                self.assertTrue(view.wait_for_async_saves(5000))
                self._app.processEvents()
                self.assertFalse(view.is_dirty)

                # 4) Modo somente leitura: alterna visualmente SEM marcar is_dirty nem iniciar save_timer
                view.set_read_only(True)
                self.assertFalse(view.is_dirty)
                canvas._begin_interaction(vp_pt, 1.0)
                canvas._end_interaction()
                self.assertFalse(canvas.tapes()[0].revealed)
                self.assertFalse(view.is_dirty)
                self.assertFalse(view._save_timer.isActive())

                # Reveal all / Hide all em read-only também não sujam nem disparam save
                self.assertEqual(view.reveal_all_tapes_on_current_page(), 1)
                self.assertTrue(canvas.tapes()[0].revealed)
                self.assertFalse(view.is_dirty)
                self.assertFalse(view._save_timer.isActive())

                self.assertEqual(view.hide_all_tapes_on_current_page(), 1)
                self.assertFalse(canvas.tapes()[0].revealed)
                self.assertFalse(view.is_dirty)
            finally:
                view.close()
                view.deleteLater()

    def test_eraser_removes_tape_atomically_with_undo_and_respects_highlighter_only(self) -> None:
        view = self._make_view()
        try:
            canvas = view.canvas
            view.set_tool(TOOL_TAPE)
            canvas.begin_tape_drag(QPointF(100.0, 160.0))
            canvas.extend_tape_drag(QPointF(260.0, 160.0))
            tape = canvas.end_tape_drag()
            self.assertIsNotNone(tape)
            self.assertEqual(canvas.tape_count, 1)

            center_scene = canvas._pages[0].mapToScene(QPointF(180.0, 160.0))
            vp_pt = QPointF(canvas.mapFromScene(center_scene))

            # Com "apenas marca-texto" ativo, borracha NÃO apaga fita
            view.set_tool(TOOL_ERASER)
            canvas.set_eraser_highlighter_only(True)
            canvas._begin_interaction(vp_pt, 1.0)
            canvas._end_interaction()
            self.assertEqual(canvas.tape_count, 1)

            # Borracha normal apaga fita com Undo/Redo atômico
            canvas.set_eraser_highlighter_only(False)
            canvas._begin_interaction(vp_pt, 1.0)
            canvas._end_interaction()
            self.assertEqual(canvas.tape_count, 0)

            view._undo.undo()
            self.assertEqual(canvas.tape_count, 1)
            view._undo.redo()
            self.assertEqual(canvas.tape_count, 0)
        finally:
            view.close()
            view.deleteLater()

    def test_z_order_opaque_coverage_dark_mode_and_revealed_visibility(self) -> None:
        self.assertGreater(Z_TAPE, Z_PEN)
        self.assertGreater(Z_PEN, Z_HIGHLIGHTER)
        self.assertGreater(Z_HIGHLIGHTER, Z_IMAGE)

        view = self._make_view(theme_key=DARK)
        try:
            canvas = view.canvas
            canvas.set_invert_pdf_colors(True)
            view.set_tool(TOOL_PEN)
            # Traço vermelho forte em y=150
            stroke = Stroke(
                id=new_stroke_id(),
                color="#ff0000",
                width=12.0,
                highlighter=False,
                points=[(120.0, 150.0, 0.5), (260.0, 150.0, 0.5)],
            )
            st_item = canvas.add_stroke(stroke)
            # Fita azul fosca exatamente em cima do traço
            tape = OcclusionTape(
                id="t_cover",
                p0=(100.0, 150.0),
                p1=(280.0, 150.0),
                width=30.0,
                color="#2a6fdb",
                revealed=False,
            )
            tp_item = canvas.add_tape(tape)
            self.assertGreater(tp_item.zValue(), st_item.zValue())

            # Renderiza a região central da fita para um QImage
            page = canvas._pages[0]
            target_scene = page.mapRectToScene(QRectF(170.0, 140.0, 40.0, 20.0))

            img_hidden = QImage(40, 20, QImage.Format.Format_ARGB32)
            img_hidden.fill(Qt.GlobalColor.white)
            painter = QPainter(img_hidden)
            canvas.scene().render(painter, QRectF(0, 0, 40, 20), target_scene)
            painter.end()
            # Pixel central deve ser predominantemente azul da fita (B > R), cobrindo o vermelho!
            c_hidden = img_hidden.pixelColor(20, 10)
            self.assertGreater(c_hidden.blue(), c_hidden.red() + 60)

            # Ao revelar a fita, o traço vermelho por baixo volta a aparecer (R > B)!
            canvas.set_tape_revealed("t_cover", True)
            img_revealed = QImage(40, 20, QImage.Format.Format_ARGB32)
            img_revealed.fill(Qt.GlobalColor.white)
            painter = QPainter(img_revealed)
            canvas.scene().render(painter, QRectF(0, 0, 40, 20), target_scene)
            painter.end()
            c_revealed = img_revealed.pixelColor(20, 10)
            self.assertGreater(c_revealed.red(), c_revealed.blue() + 60)
        finally:
            view.close()
            view.deleteLater()

    def test_pdf_export_covers_hidden_tape_and_skips_revealed_tape(self) -> None:
        import pymupdf

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pdf_out = (root / "tapes_export.pdf").resolve()

            view = self._make_view()
            try:
                canvas = view.canvas
                # Dois traços vermelhos: um em y=160 (coberto por fita oculta), outro em y=260 (fita revelada)
                canvas.add_stroke(
                    Stroke(
                        id=new_stroke_id(),
                        color="#e11d48",
                        width=16.0,
                        highlighter=False,
                        points=[(120.0, 160.0, 0.5), (300.0, 160.0, 0.5)],
                    )
                )
                canvas.add_stroke(
                    Stroke(
                        id=new_stroke_id(),
                        color="#e11d48",
                        width=16.0,
                        highlighter=False,
                        points=[(120.0, 260.0, 0.5), (300.0, 260.0, 0.5)],
                    )
                )
                canvas.add_tape(
                    OcclusionTape(
                        id="t_hidden",
                        p0=(100.0, 160.0),
                        p1=(320.0, 160.0),
                        width=32.0,
                        color="#2563eb",
                        revealed=False,
                    )
                )
                canvas.add_tape(
                    OcclusionTape(
                        id="t_shown",
                        p0=(100.0, 260.0),
                        p1=(320.0, 260.0),
                        width=32.0,
                        color="#2563eb",
                        revealed=True,
                    )
                )

                self.assertTrue(view.export_to_pdf(pdf_out))
                self.assertTrue(pdf_out.is_file())

                doc = pymupdf.open(str(pdf_out))
                try:
                    page = doc[0]
                    pix = page.get_pixmap(dpi=72)
                    qimg = QImage(
                        pix.samples,
                        pix.width,
                        pix.height,
                        pix.stride,
                        QImage.Format.Format_RGB888,
                    ).copy()
                    sx = pix.width / canvas._pages[0].page.width
                    sy = pix.height / canvas._pages[0].page.height
                    c_hidden = QColor(qimg.pixel(int(210 * sx), int(160 * sy)))
                    c_shown = QColor(qimg.pixel(int(210 * sx), int(260 * sy)))
                    # Fita oculta cobre de azul opaco
                    self.assertGreater(c_hidden.blue(), c_hidden.red() + 60)
                    # Fita revelada NÃO cobre o traço vermelho
                    self.assertGreater(c_shown.red(), c_shown.blue() + 60)
                finally:
                    doc.close()
            finally:
                view.close()
                view.deleteLater()

    def test_large_tape_rendering_edge_click_and_pdf_export(self) -> None:
        import pymupdf

        from mdnotes.drawing.tape import TAPE_WIDTH_PRESETS

        large_w = TAPE_WIDTH_PRESETS["large"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pdf_out = (root / "large_tape.pdf").resolve()

            view = self._make_view()
            try:
                canvas = view.canvas
                # Dois traços paralelos separados por 40px (simulando escrita alta / linha dupla)
                for y_line in (180.0, 220.0):
                    canvas.add_stroke(
                        Stroke(
                            id=new_stroke_id(),
                            color="#e11d48",
                            width=8.0,
                            highlighter=False,
                            points=[(120.0, y_line, 0.5), (300.0, y_line, 0.5)],
                        )
                    )
                canvas.add_tape(
                    OcclusionTape(
                        id="t_large",
                        p0=(100.0, 200.0),
                        p1=(320.0, 200.0),
                        width=large_w,
                        color="#2563eb",
                        revealed=False,
                    )
                )

                # Clique próximo à borda superior (y=180) ainda acerta a fita Grande e alterna revealed
                edge_scene = canvas._pages[0].mapToScene(QPointF(210.0, 180.0))
                self.assertIsNotNone(canvas.tape_at(edge_scene))
                self.assertTrue(view.export_to_pdf(pdf_out))

                doc = pymupdf.open(str(pdf_out))
                try:
                    pix = doc[0].get_pixmap(dpi=72)
                    qimg = QImage(
                        pix.samples,
                        pix.width,
                        pix.height,
                        pix.stride,
                        QImage.Format.Format_RGB888,
                    ).copy()
                    sx = pix.width / canvas._pages[0].page.width
                    sy = pix.height / canvas._pages[0].page.height
                    # Ambas as linhas (y=180 e y=220) devem estar cobertas de azul opaco
                    for y_line in (180.0, 220.0):
                        c = QColor(qimg.pixel(int(210 * sx), int(y_line * sy)))
                        self.assertGreater(c.blue(), c.red() + 60)
                finally:
                    doc.close()
            finally:
                view.close()
                view.deleteLater()


if __name__ == "__main__":
    unittest.main()
