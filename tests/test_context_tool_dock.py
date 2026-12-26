"""Testes unitários da barra vertical flutuante contextual do viewport de desenho."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, storage
from mdnotes.drawing.canvas import (
    ERASER_SIZE_PRESETS,
    TOOL_CHALK,
    TOOL_ERASER,
    TOOL_HAND,
    TOOL_LASER,
    TOOL_LASSO,
    TOOL_PEN,
    TOOL_SELECT,
)
from mdnotes.drawing.context_dock import CONTEXT_DOCK_RIGHT_MARGIN
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import Stroke, new_stroke_id
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES, stylesheet
from mdnotes.window import MainWindow


class TestContextToolDock(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        i18n.set_language("en")

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)

    def _make_view(self, width: int = 960, height: int = 680) -> DrawingView:
        view = DrawingView(use_opengl=False)
        view.apply_theme(PALETTES[LIGHT])
        view.resize(width, height)
        view.show()
        self._app.processEvents()
        return view

    def test_contextual_visibility_switches_with_tool_and_read_only(self) -> None:
        view = self._make_view()
        try:
            dock = view.context_tool_dock

            view.set_tool(TOOL_PEN)
            self._app.processEvents()
            self.assertEqual(dock.mode, "writing")
            self.assertTrue(dock.isVisible())
            self.assertTrue(dock.pen_btn.isChecked())

            view.set_tool(TOOL_CHALK)
            self._app.processEvents()
            self.assertEqual(dock.mode, "writing")
            self.assertTrue(dock.isVisible())
            self.assertTrue(dock.chalk_btn.isChecked())

            view.set_width_preset("highlighter")
            self._app.processEvents()
            self.assertEqual(dock.mode, "writing")
            self.assertTrue(dock.isVisible())
            self.assertTrue(dock.highlighter_btn.isChecked())

            view.set_tool(TOOL_ERASER)
            self._app.processEvents()
            self.assertEqual(dock.mode, "eraser")
            self.assertTrue(dock.isVisible())

            for hidden_tool in (TOOL_HAND, TOOL_LASSO, TOOL_SELECT, TOOL_LASER):
                view.set_tool(hidden_tool)
                self._app.processEvents()
                self.assertEqual(dock.mode, "hidden", f"Esperado oculto para {hidden_tool}")
                self.assertFalse(dock.isVisible(), f"Dock deveria estar oculto para {hidden_tool}")

            view.set_tool(TOOL_PEN)
            self._app.processEvents()
            self.assertEqual(dock.mode, "writing")

            view.set_read_only(True)
            self._app.processEvents()
            self.assertEqual(dock.mode, "hidden")
            self.assertFalse(dock.isVisible())

            view.set_read_only(False)
            self._app.processEvents()
            self.assertEqual(dock.mode, "writing")
            self.assertTrue(dock.isVisible())
        finally:
            view.close()

    def test_bidirectional_sync_color_thickness_and_eraser_options(self) -> None:
        view = self._make_view()
        try:
            dock = view.context_tool_dock
            view.set_tool(TOOL_PEN)
            self._app.processEvents()

            # Espessura via popover do dock -> sincroniza canvas e dock
            view.toggle_context_thickness_popover()
            self._app.processEvents()
            self.assertTrue(view.context_thickness_popover.isVisible())
            view.context_thickness_popover.buttons["thick"].click()
            self._app.processEvents()
            self.assertAlmostEqual(view.canvas.pen_width, 4.2, places=2)
            self.assertEqual(dock._active_width_preset, "thick")

            # Espessura via API/atalho -> sincroniza dock e popover
            view.set_width_preset("thin")
            self._app.processEvents()
            self.assertEqual(dock._active_width_preset, "thin")
            self.assertTrue(view.context_thickness_popover.buttons["thin"].isChecked())

            # Cor via dock -> sincroniza estado e canvas
            dock.color_swatch_btns[2].click()
            self._app.processEvents()
            target_slot = dock._quick_slot_indices[2]
            self.assertEqual(view._active_color_slot, target_slot)
            self.assertTrue(dock.color_swatch_btns[2].isChecked())

            # Cor via API/atalho -> sincroniza dock
            view.select_color_slot(1)
            self._app.processEvents()
            self.assertEqual(dock._active_color_slot, 1)

            # Modo borracha: tamanhos e filtro apenas marca-texto
            view.set_tool(TOOL_ERASER)
            self._app.processEvents()
            for key in ("small", "medium", "large"):
                dock.eraser_size_btns[key].click()
                self._app.processEvents()
                self.assertEqual(view.canvas.eraser_size_preset, key)
                self.assertAlmostEqual(
                    view.canvas.eraser_radius_px, ERASER_SIZE_PRESETS[key], places=2
                )
                self.assertAlmostEqual(
                    view.canvas._ring_cursor_diameter(),
                    max(12.0, ERASER_SIZE_PRESETS[key] * 2.0),
                    places=2,
                )

            # Filtro highlighter_only preserva traço comum e apaga apenas marca-texto
            pen_stroke = Stroke(
                id=new_stroke_id(),
                points=[[100.0, 100.0, 0.5], [160.0, 100.0, 0.5]],
                color="ink",
                width=2.6,
                highlighter=False,
            )
            hl_stroke = Stroke(
                id=new_stroke_id(),
                points=[[100.0, 100.0, 0.5], [160.0, 100.0, 0.5]],
                color="#facc15",
                width=14.0,
                highlighter=True,
            )
            view.canvas.add_stroke(pen_stroke)
            view.canvas.add_stroke(hl_stroke)
            self.assertEqual(len(view.canvas.strokes()), 2)

            view.toggle_eraser_mode_popover()
            self._app.processEvents()
            view.eraser_mode_popover.highlighter_only_btn.click()
            self._app.processEvents()
            self.assertTrue(view.canvas.eraser_highlighter_only)

            erased = view.canvas.erase_at(QPointF(130.0, 100.0))
            self.assertEqual(len(erased), 1)
            self.assertTrue(erased[0].highlighter)
            remaining = view.canvas.strokes()
            self.assertEqual(len(remaining), 1)
            self.assertFalse(remaining[0].highlighter)

            # Opções reais da borracha (scribble-to-erase e botão lateral)
            view.toggle_eraser_options_popover()
            self._app.processEvents()
            self.assertTrue(view.eraser_options_popover.isVisible())
            orig_scribble = view.canvas.pen_settings.riscar_apagar
            view.eraser_options_popover.scribble_erase_check.setChecked(not orig_scribble)
            self._app.processEvents()
            self.assertEqual(view.canvas.pen_settings.riscar_apagar, not orig_scribble)
        finally:
            view.close()

    def test_top_draw_toolbar_preserves_main_tools_and_removes_duplicate_color_width_controls(
        self,
    ) -> None:
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QToolButton

        view = self._make_view()
        try:
            for btn in (
                view.pen_btn,
                view.width_btns["highlighter"],
                view.chalk_btn,
                view.eraser_btn,
            ):
                self.assertTrue(
                    view._toolbar.isAncestorOf(btn),
                    f"Botão {btn} deve permanecer na DrawToolbar superior",
                )
                self.assertFalse(btn.isHidden())

            # Nenhum swatch de cor, seletor de cor ou botão de tamanho duplicado na DrawToolbar
            self.assertFalse(hasattr(view, "color_slot_buttons"))
            self.assertFalse(hasattr(view, "color_picker_btn"))
            self.assertEqual(list(view.width_btns.keys()), ["highlighter"])
            toolbar_btns = view._toolbar.findChildren(QToolButton)
            self.assertFalse(any(b.objectName() == "DrawColorSwatchBtn" for b in toolbar_btns))
            self.assertFalse(any(b.objectName() == "DrawSizeBtn" for b in toolbar_btns))

            # Escala útil dos ícones com dropdown (Caneta e Giz) corresponde aos ícones sem seta (20px)
            def _glyph_height(btn: QToolButton, max_logical_x: int | None = None) -> int:
                sz = btn.iconSize()
                pm = btn.icon().pixmap(QSize(sz.width(), sz.height()), 2.0)
                img = pm.toImage()
                w = img.width() if max_logical_x is None else min(img.width(), max_logical_x * 2)
                ys = [
                    y
                    for y in range(img.height())
                    for x in range(w)
                    if img.pixelColor(x, y).alpha() > 20
                ]
                return (max(ys) - min(ys) + 1) if ys else 0

            h_pen = _glyph_height(view.pen_btn, max_logical_x=20)
            h_chalk = _glyph_height(view.chalk_btn, max_logical_x=20)
            h_hl = _glyph_height(view.width_btns["highlighter"])
            h_eraser = _glyph_height(view.eraser_btn)
            self.assertLessEqual(abs(h_pen - h_eraser), 4)
            self.assertLessEqual(abs(h_hl - h_eraser), 4)
            self.assertLessEqual(abs(h_chalk - h_eraser), 4)

            # Giz redesenhado (cilindro + traço texturizado + pontinhos) é claramente distinto da Borracha
            from mdnotes import icons

            chalk_img = icons.icon("chalk", "#181A1F", size=20, stroke=1.9).pixmap(
                QSize(20, 20), 2.0
            ).toImage()
            eraser_img = icons.icon("eraser", "#181A1F", size=20).pixmap(
                QSize(20, 20), 2.0
            ).toImage()
            diff_pixels = sum(
                1
                for y in range(chalk_img.height())
                for x in range(chalk_img.width())
                if (chalk_img.pixelColor(x, y).alpha() > 40)
                != (eraser_img.pixelColor(x, y).alpha() > 40)
            )
            self.assertGreater(diff_pixels, 200)

            # No tema Azul-ardósia, ícone ativo tem alto contraste sobre o botão :checked (#385A8A)
            view.apply_theme(PALETTES[BLUE])
            view.set_tool(TOOL_PEN)
            self._app.processEvents()
            blue_pen_img = view.pen_btn.icon().pixmap(view.pen_btn.iconSize(), 2.0).toImage()
            active_lumas = [
                0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
                for y in range(blue_pen_img.height())
                for x in range(40)
                if (c := blue_pen_img.pixelColor(x, y)).alpha() > 180
            ]
            self.assertTrue(active_lumas)
            self.assertGreater(sum(active_lumas) / len(active_lumas), 210.0)
        finally:
            view.close()

    def test_writing_order_matches_top_toolbar_all_presets_present_and_no_redundant_chevron(
        self,
    ) -> None:
        from mdnotes.drawing.view import TOOLBAR_COLOR_SLOT_INDICES

        view = self._make_view()
        try:
            dock = view.context_tool_dock
            view.set_tool(TOOL_PEN)
            self._app.processEvents()

            # Ordem idêntica entre topo (horizontal) e barra direita (vertical): Caneta -> Marca-texto -> Giz
            top_hl = view.width_btns["highlighter"]
            self.assertLess(view.pen_btn.x(), top_hl.x())
            self.assertLess(top_hl.x(), view.chalk_btn.x())
            self.assertLess(dock.pen_btn.y(), dock.highlighter_btn.y())
            self.assertLess(dock.highlighter_btn.y(), dock.chalk_btn.y())

            # Botão circular redundante '⌄' removido
            self.assertFalse(hasattr(dock, "active_color_btn"))

            # Todos os 5 presets de cor do topo presentes na barra direita + botão '+'
            self.assertEqual(len(dock.color_swatch_btns), len(TOOLBAR_COLOR_SLOT_INDICES))
            self.assertEqual(dock._quick_slot_indices, TOOLBAR_COLOR_SLOT_INDICES)
            self.assertTrue(dock.custom_color_btn.isVisible())

            # Testa sincronização de todos os 5 slots, incluindo amarelo no 5º preset
            fifth_slot = TOOLBAR_COLOR_SLOT_INDICES[-1]
            view.set_slot_color(fifth_slot, "#facc15", persist=False)
            self._app.processEvents()
            dock.color_swatch_btns[-1].click()
            self._app.processEvents()
            self.assertEqual(view._active_color_slot, fifth_slot)
            self.assertEqual(view.canvas.color, "#facc15")
            self.assertTrue(dock.color_swatch_btns[-1].isChecked())

            # Clicar novamente na bolinha ativa abre o seletor de cor completa
            dock.color_swatch_btns[-1].click()
            self._app.processEvents()
            self.assertTrue(view.color_popover.isVisible())
        finally:
            view.close()

    def test_right_edge_positioning_avoids_scrollbar_and_tracks_right_sidebar_and_split_view(
        self,
    ) -> None:
        from PySide6.QtCore import QSettings

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td).resolve()
            drawing_path = (ws / "sketch.taedraw").resolve()
            storage.create_drawing(ws, "sketch")
            settings = QSettings(str((ws / "test.ini").resolve()), QSettings.Format.IniFormat)

            win = MainWindow(settings=settings)
            win.resize(1280, 760)
            win.set_folder(ws)
            win.open_note(drawing_path)
            win.show()
            self._app.processEvents()
            try:
                view = win._active_drawing_view()
                self.assertIsNotNone(view)
                assert view is not None
                dock = view.context_tool_dock
                self.assertTrue(dock.isVisible())

                def _assert_inside_canvas_without_scrollbar_overlap(target_view: DrawingView) -> None:
                    target_dock = target_view.context_tool_dock
                    canvas_rect = target_view.canvas.geometry()
                    sb = target_view.canvas.verticalScrollBar()
                    sb_w = sb.width() if (sb.isVisible() and sb.width() > 0) else 0
                    max_right = (
                        canvas_rect.x() + canvas_rect.width() - sb_w - CONTEXT_DOCK_RIGHT_MARGIN
                    )
                    dock_right = target_dock.x() + target_dock.width()
                    self.assertLessEqual(
                        dock_right,
                        max_right + 1,
                        f"Dock ({dock_right}) invadiu área da scrollbar/margem ({max_right})",
                    )
                    self.assertGreaterEqual(target_dock.x(), canvas_rect.x() + 8)

                # Garante RightSidebar fechada primeiro para medir a largura cheia
                if win.right_sidebar.isVisible():
                    win.toggle_right_sidebar()
                    self._app.processEvents()
                _assert_inside_canvas_without_scrollbar_overlap(view)
                x_closed = dock.x()

                # Abre a RightSidebar (Pomodoro) e verifica acompanhamento do viewport
                win.toggle_right_sidebar()
                self._app.processEvents()
                self.assertTrue(win.right_sidebar.isVisible())
                _assert_inside_canvas_without_scrollbar_overlap(view)
                self.assertLess(dock.x(), x_closed)

                # Fecha a RightSidebar novamente
                win.toggle_right_sidebar()
                self._app.processEvents()
                _assert_inside_canvas_without_scrollbar_overlap(view)
                self.assertEqual(dock.x(), x_closed)

                # Split view real: abre o mesmo desenho ao lado
                win.open_note_to_side(drawing_path)
                self._app.processEvents()
                self.assertTrue(win.is_split_open)
                _assert_inside_canvas_without_scrollbar_overlap(view)

                # Painel secundário em modo somente leitura mantém dock oculto
                secondary = DrawingView(use_opengl=False)
                secondary.set_read_only(True)
                secondary.resize(500, 600)
                secondary.show()
                self._app.processEvents()
                try:
                    self.assertEqual(secondary.context_tool_dock.mode, "hidden")
                    self.assertFalse(secondary.context_tool_dock.isVisible())
                finally:
                    secondary.close()
            finally:
                win.close()
                self._app.processEvents()

    def test_i18n_parity_and_three_themes_qss(self) -> None:
        required_keys = [
            "draw.context.thickness_tooltip",
            "draw.context.width_thin",
            "draw.context.width_medium",
            "draw.context.width_thick",
            "draw.context.active_color_tooltip",
            "draw.context.custom_color_tooltip",
            "draw.eraser.mode_stroke",
            "draw.eraser.mode_highlighter_only",
            "draw.eraser.mode_tooltip",
            "draw.eraser.options_tooltip",
            "draw.eraser.size_small",
            "draw.eraser.size_medium",
            "draw.eraser.size_large",
        ]
        for lang in ("en", "pt_BR"):
            i18n.set_language(lang)
            for key in required_keys:
                val = i18n.tr(key, mode="Test") if "{mode}" in i18n.TRANSLATIONS[lang].get(key, "") else i18n.tr(key)
                self.assertNotEqual(val, key, f"Chave ausente em {lang}: {key}")
                self.assertTrue(val.strip())

        for theme_name in (LIGHT, DARK, BLUE):
            qss = stylesheet(PALETTES[theme_name])
            self.assertIn("QFrame#DrawingContextDock", qss)
            self.assertIn("QFrame#ContextDockPopover", qss)
            self.assertIn("QToolButton#ContextDockBtn", qss)
            self.assertIn("QFrame#ContextDockDivider", qss)

        light_qss = stylesheet(PALETTES[LIGHT])
        self.assertIn("#FAF9F6", light_qss)


if __name__ == "__main__":
    unittest.main()
