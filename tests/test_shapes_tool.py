"""Testes unitários da ferramenta de Formas Geométricas e do modo Formas no dock contextual."""

from __future__ import annotations

import math
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from mdnotes import i18n
from mdnotes.drawing.canvas import (
    TOOL_ERASER,
    TOOL_PEN,
    TOOL_SHAPE,
)
from mdnotes.drawing.shapes import (
    ALL_SHAPE_KINDS,
    PARAMETRIC_SHAPES,
    SHAPE_ARROW_CURVE,
    SHAPE_ARROW_ORTHO,
    SHAPE_AUTO,
    SHAPE_DIAMOND,
    SHAPE_ELLIPSE,
    SHAPE_MIN_DRAG_PX,
    SHAPE_RECT,
    SHAPE_ROUNDED_RECT,
    SHAPE_TRIANGLE,
    generate_shape_points,
)
from mdnotes.drawing.view import DrawingView
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES


def _alpha_bbox(img: QImage) -> tuple[int, int, int, int] | None:
    """Retorna (min_x, min_y, max_x, max_y) dos pixels não transparentes."""
    w, h = img.width(), img.height()
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            if img.pixelColor(x, y).alpha() > 20:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x < min_x:
        return None
    return (min_x, min_y, max_x, max_y)


class TestShapesGeometry(unittest.TestCase):
    def test_all_parametric_shapes_generate_points_in_all_quadrants(self) -> None:
        quadrants = [
            ((100.0, 100.0), (260.0, 200.0)),  # +dx, +dy
            ((260.0, 100.0), (100.0, 200.0)),  # -dx, +dy
            ((100.0, 200.0), (260.0, 100.0)),  # +dx, -dy
            ((260.0, 200.0), (100.0, 100.0)),  # -dx, -dy
        ]
        for kind in PARAMETRIC_SHAPES:
            for p0, p1 in quadrants:
                pts = generate_shape_points(kind, p0, p1, lock_aspect=False)
                self.assertGreaterEqual(len(pts), 8, f"{kind} gerou poucos pontos para {p0}->{p1}")
                for x, y, pressure in pts:
                    self.assertTrue(math.isfinite(x) and math.isfinite(y))
                    self.assertGreater(pressure, 0.0)
                    self.assertLessEqual(pressure, 1.0)
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                # Para formas fechadas, o bounding box deve casar exatamente com (p0, p1)
                if kind in (SHAPE_RECT, SHAPE_ELLIPSE, SHAPE_TRIANGLE, SHAPE_DIAMOND, SHAPE_ROUNDED_RECT):
                    self.assertAlmostEqual(min(xs), 100.0, delta=2.0, msg=f"{kind} min_x")
                    self.assertAlmostEqual(max(xs), 260.0, delta=2.0, msg=f"{kind} max_x")
                    self.assertAlmostEqual(min(ys), 100.0, delta=2.0, msg=f"{kind} min_y")
                    self.assertAlmostEqual(max(ys), 200.0, delta=2.0, msg=f"{kind} max_y")
                    # Forma fechada volta ao ponto inicial
                    self.assertAlmostEqual(pts[0][0], pts[-1][0], delta=1.0, msg=f"{kind} fechamento x")
                    self.assertAlmostEqual(pts[0][1], pts[-1][1], delta=1.0, msg=f"{kind} fechamento y")

    def test_shift_lock_aspect_produces_square_and_circle(self) -> None:
        for kind in (SHAPE_RECT, SHAPE_ELLIPSE, SHAPE_TRIANGLE, SHAPE_DIAMOND, SHAPE_ROUNDED_RECT):
            pts = generate_shape_points(kind, (50.0, 50.0), (210.0, 120.0), lock_aspect=True)
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            span_x = max(xs) - min(xs)
            span_y = max(ys) - min(ys)
            self.assertAlmostEqual(span_x, 160.0, delta=2.5, msg=f"{kind} span_x com Shift")
            self.assertAlmostEqual(span_y, 160.0, delta=2.5, msg=f"{kind} span_y com Shift")

    def test_connectors_reach_endpoint_and_support_shift_snap(self) -> None:
        for kind in (SHAPE_ARROW_ORTHO, SHAPE_ARROW_CURVE):
            pts = generate_shape_points(kind, (80.0, 80.0), (240.0, 160.0), lock_aspect=False)
            self.assertGreater(len(pts), 15)
            # Pelo menos um ponto toca exatamente a ponta p1
            min_dist_p1 = min(math.hypot(x - 240.0, y - 160.0) for x, y, _ in pts)
            self.assertLessEqual(min_dist_p1, 1.0, f"{kind} não alcançou p1")

            # Com Shift e pequeno desvio em Y, trava horizontal (y == 80)
            pts_snap = generate_shape_points(kind, (80.0, 80.0), (240.0, 92.0), lock_aspect=True)
            min_dist_snapped = min(math.hypot(x - 240.0, y - 80.0) for x, y, _ in pts_snap)
            self.assertLessEqual(min_dist_snapped, 1.5, f"{kind} snap horizontal com Shift")

    def test_zero_drag_has_no_segments(self) -> None:
        for kind in PARAMETRIC_SHAPES:
            pts = generate_shape_points(kind, (100.0, 100.0), (100.0, 100.0))
            self.assertLess(len(pts), 2, f"{kind} não deve gerar segmento em arrasto zero")


class TestShapesCanvasAndDock(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        i18n.set_language("en")

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)

    def _make_view(self, width: int = 1024, height: int = 700) -> DrawingView:
        view = DrawingView(use_opengl=False)
        view.apply_theme(PALETTES[LIGHT])
        view.resize(width, height)
        view.show()
        self._app.processEvents()
        return view

    def test_live_preview_micro_drag_atomic_undo_redo_and_eraser(self) -> None:
        view = self._make_view()
        try:
            canvas = view.canvas
            view.set_tool(TOOL_SHAPE)
            view.set_shape_kind(SHAPE_RECT)
            self._app.processEvents()

            # Micro-arrasto (< SHAPE_MIN_DRAG_PX) não deve criar traço nem sujar o documento
            canvas.begin_shape_drag(QPointF(100.0, 100.0))
            canvas.extend_shape_drag(
                QPointF(100.0 + SHAPE_MIN_DRAG_PX * 0.4, 101.0),
                lock_aspect=False,
            )
            self.assertIsNone(canvas.end_shape_drag())
            self.assertEqual(len(canvas.strokes()), 0)
            self.assertFalse(view._undo.canUndo())
            self.assertFalse(view.is_dirty)

            # Live preview: ativo durante arraste, sem poluir undo nem criar traço antes de soltar
            canvas.begin_shape_drag(QPointF(120.0, 120.0))
            canvas.extend_shape_drag(QPointF(280.0, 220.0), lock_aspect=False)
            self.assertTrue(canvas.is_shape_preview_active)
            self.assertEqual(len(canvas.strokes()), 0)
            self.assertFalse(view._undo.canUndo())
            self.assertFalse(view.is_dirty)

            # Soltar grava 1 traço atômico
            stroke = canvas.end_shape_drag()
            self.assertIsNotNone(stroke)
            self.assertFalse(canvas.is_shape_preview_active)
            self.assertEqual(len(canvas.strokes()), 1)
            self.assertTrue(view._undo.canUndo())

            # Undo/Redo atômico
            view._undo.undo()
            self.assertEqual(len(canvas.strokes()), 0)
            view._undo.redo()
            self.assertEqual(len(canvas.strokes()), 1)

            # Conector ortogonal também é 1 traço atômico removível pela borracha
            view.set_shape_kind(SHAPE_ARROW_ORTHO)
            canvas.begin_shape_drag(QPointF(120.0, 300.0))
            canvas.extend_shape_drag(QPointF(300.0, 380.0), lock_aspect=False)
            self.assertIsNotNone(canvas.end_shape_drag())
            self.assertEqual(len(canvas.strokes()), 2)

            view.set_tool(TOOL_ERASER)
            canvas.erase_at(QPointF(300.0, 380.0))
            self.assertEqual(len(canvas.strokes()), 1)
        finally:
            view.close()
            view.deleteLater()

    def test_taedraw_persistence_and_pdf_export(self) -> None:
        from mdnotes.drawing_model import dumps_document

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            taedraw_path = (root / "shapes_demo.taedraw").resolve()
            pdf_path = (root / "shapes_demo.pdf").resolve()
            taedraw_path.write_text(dumps_document([]), encoding="utf-8")

            view = self._make_view()
            try:
                view.load_file(taedraw_path)
                view.set_tool(TOOL_SHAPE)
                view.set_color("#2563eb")
                view.set_width_preset("large")

                for idx, kind in enumerate(PARAMETRIC_SHAPES):
                    view.set_shape_kind(kind)
                    y0 = 80.0 + idx * 90.0
                    view.canvas.begin_shape_drag(QPointF(80.0, y0))
                    view.canvas.extend_shape_drag(
                        QPointF(240.0, y0 + 60.0),
                        lock_aspect=(kind == SHAPE_ELLIPSE),
                    )
                    created = view.canvas.end_shape_drag()
                    self.assertIsNotNone(created, f"Falha ao criar {kind}")

                self.assertEqual(len(view.canvas.strokes()), len(PARAMETRIC_SHAPES))
                self.assertTrue(view.save_async())
                self.assertTrue(view.wait_for_async_saves(5000))
                self.assertTrue(taedraw_path.exists())

                # Exportação PDF leve
                self.assertTrue(view.export_to_pdf(pdf_path))
                self.assertTrue(pdf_path.exists())
                self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))
            finally:
                view.close()
                view.deleteLater()

            # Reabre em nova DrawingView e confirma persistência dos traços
            reopened = self._make_view()
            try:
                reopened.load_file(taedraw_path)
                self.assertEqual(reopened.path.resolve(), taedraw_path)
                self.assertEqual(len(reopened.canvas.strokes()), len(PARAMETRIC_SHAPES))
                for stroke in reopened.canvas.strokes():
                    self.assertEqual(stroke.color, "#2563eb")
                    self.assertGreaterEqual(len(stroke.points), 8)
            finally:
                reopened.close()
                reopened.deleteLater()

    def test_auto_shape_does_not_break_pen_draw_and_hold_setting(self) -> None:
        from mdnotes.drawing_model import PenSettings

        view = self._make_view()
        try:
            cur = view.canvas.pen_settings
            view.canvas.set_pen_settings(
                PenSettings(
                    espessura=cur.espessura,
                    sensibilidade_pressao=cur.sensibilidade_pressao,
                    curva_gamma=cur.curva_gamma,
                    suavizacao=cur.suavizacao,
                    ajuste_formas=False,
                    riscar_apagar=cur.riscar_apagar,
                    botao_borracha=cur.botao_borracha,
                )
            )
            self.assertFalse(view.canvas.pen_settings.ajuste_formas)

            # Em TOOL_SHAPE + SHAPE_AUTO, draw-and-hold funciona mesmo com ajuste_formas=False na caneta
            view.set_tool(TOOL_SHAPE)
            view.set_shape_kind(SHAPE_AUTO)
            cx, cy, r = 200.0, 200.0, 50.0
            view.canvas.begin_stroke(QPointF(cx + r, cy), 0.5)
            for step in range(1, 37):
                ang = 2.0 * math.pi * step / 36.0
                view.canvas.extend_stroke(QPointF(cx + r * math.cos(ang), cy + r * math.sin(ang)), 0.5)
            view.canvas._on_hold_timeout()
            self.assertTrue(view.canvas.is_shape_snapped)
            view.canvas.end_stroke()

            # Ao voltar para Caneta, ajuste_formas continua intacto (False)
            view.set_tool(TOOL_PEN)
            self.assertFalse(view.canvas.pen_settings.ajuste_formas)
        finally:
            view.close()
            view.deleteLater()

    def test_context_dock_shapes_mode_sync_compact_height_readonly_and_i18n(self) -> None:
        view = self._make_view(width=960, height=720)
        try:
            dock = view.context_tool_dock
            view.set_tool(TOOL_SHAPE)
            self._app.processEvents()

            self.assertEqual(dock.mode, "shapes")
            self.assertTrue(dock.isVisible())
            self.assertTrue(view.shape_btn.isChecked())

            # 8 botões de forma + 1 espessura + 1 botão único de cor = 10 controles compactos
            self.assertEqual(tuple(dock.shape_btns.keys()), ALL_SHAPE_KINDS)
            self.assertEqual(len(dock.shape_btns), 8)
            self.assertTrue(dock.shape_thickness_btn.isVisible())
            self.assertTrue(dock.shape_color_btn.isVisible())

            # Altura compacta cabe folgada em 720p e split view sem scroll
            self.assertLessEqual(dock.height(), 360)
            self.assertLess(dock.height(), view.canvas.viewport().height())

            # Troca de forma pelo dock sincroniza o canvas
            dock.shape_btns[SHAPE_DIAMOND].click()
            self._app.processEvents()
            self.assertEqual(view.canvas.shape_kind, SHAPE_DIAMOND)
            self.assertTrue(dock.shape_btns[SHAPE_DIAMOND].isChecked())

            # Troca de espessura e cor mantém TOOL_SHAPE ativo (não volta para TOOL_PEN)
            view.set_width_preset("large")
            self._app.processEvents()
            self.assertEqual(view.canvas.tool, TOOL_SHAPE)
            self.assertEqual(dock.mode, "shapes")

            view.set_color("#dc2626")
            self._app.processEvents()
            self.assertEqual(view.canvas.tool, TOOL_SHAPE)
            self.assertEqual(view.canvas.color, "#dc2626")
            self.assertEqual(dock.mode, "shapes")

            # Modo somente leitura oculta o dock e desabilita o botão
            view.set_read_only(True)
            self._app.processEvents()
            self.assertEqual(dock.mode, "hidden")
            self.assertFalse(dock.isVisible())
            self.assertFalse(view.shape_btn.isEnabled())

            view.set_read_only(False)
            view.set_tool(TOOL_SHAPE)
            self._app.processEvents()
            self.assertEqual(dock.mode, "shapes")
            self.assertTrue(dock.isVisible())

            # i18n en / pt_BR
            i18n.set_language("en")
            view.retranslate_ui()
            self.assertIn("Shapes", view.shape_btn.toolTip())
            self.assertEqual(dock.shape_btns[SHAPE_RECT].toolTip(), "Rectangle")

            i18n.set_language("pt_BR")
            view.retranslate_ui()
            self.assertIn("Formas", view.shape_btn.toolTip())
            self.assertEqual(dock.shape_btns[SHAPE_RECT].toolTip(), "Retângulo")
        finally:
            view.close()
            view.deleteLater()

    def test_toolbar_shapes_icon_scale_and_no_clipping_across_themes(self) -> None:
        view = self._make_view()
        try:
            for theme_key in (LIGHT, DARK, BLUE):
                view.apply_theme(PALETTES[theme_key])
                self._app.processEvents()

                shape_img = view.shape_btn.icon().pixmap(QSize(20, 20)).toImage()
                eraser_img = view.eraser_btn.icon().pixmap(QSize(20, 20)).toImage()
                lasso_img = view.lasso_btn.icon().pixmap(QSize(20, 20)).toImage()

                s_box = _alpha_bbox(shape_img)
                e_box = _alpha_bbox(eraser_img)
                l_box = _alpha_bbox(lasso_img)
                self.assertIsNotNone(s_box, f"Ícone de Formas vazio no tema {theme_key}")
                self.assertIsNotNone(e_box)
                self.assertIsNotNone(l_box)

                s_h = s_box[3] - s_box[1] + 1
                e_h = e_box[3] - e_box[1] + 1
                l_h = l_box[3] - l_box[1] + 1

                # Altura óptica compatível com eraser e lasso (sem encolhimento)
                self.assertAlmostEqual(s_h, e_h, delta=4, msg=f"Altura Formas vs Borracha ({theme_key})")
                self.assertAlmostEqual(s_h, l_h, delta=4, msg=f"Altura Formas vs Laço ({theme_key})")

                # Sem clipping nas bordas do pixmap
                self.assertGreaterEqual(s_box[0], 0)
                self.assertGreaterEqual(s_box[1], 0)
                self.assertLess(s_box[2], shape_img.width())
                self.assertLess(s_box[3], shape_img.height())
        finally:
            view.close()
            view.deleteLater()

    def test_i18n_parity_for_shape_keys(self) -> None:
        en_keys = set(i18n.TRANSLATIONS["en"].keys())
        pt_keys = set(i18n.TRANSLATIONS["pt_BR"].keys())
        self.assertEqual(en_keys, pt_keys)
        for key in (
            "draw.tool.shapes",
            "draw.shape.auto",
            "draw.shape.arrow_ortho",
            "draw.shape.arrow_curve",
            "draw.shape.rect",
            "draw.shape.ellipse",
            "draw.shape.triangle",
            "draw.shape.diamond",
            "draw.shape.rounded_rect",
            "draw.shape.color_tooltip",
        ):
            self.assertIn(key, en_keys)
            self.assertIn(key, pt_keys)


if __name__ == "__main__":
    unittest.main()
