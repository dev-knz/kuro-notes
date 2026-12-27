"""Testes unitários do botão Tape, modo Fita no ContextualToolDock, atalho T e Command Palette (Commit 5)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtWidgets import QApplication

from mdnotes import i18n
from mdnotes.drawing import TOOL_TAPE
from mdnotes.drawing.tape import TAPE_COLOR_PRESETS, TAPE_WIDTH_PRESETS, OcclusionTape
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import dumps_document
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES
from mdnotes.window import MainWindow


def _alpha_bbox(img: QImage) -> tuple[int, int, int, int] | None:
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


def _image_bytes(img: QImage) -> bytes:
    rgba = img.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = rgba.constBits()
    return bytes(ptr)


class TestTapeToolbarAndDockUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()
        i18n.set_language("en")

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)

    def _make_view(self, width: int = 960, height: int = 720) -> DrawingView:
        view = DrawingView(use_opengl=False)
        view.apply_theme(PALETTES[LIGHT])
        view.resize(width, height)
        view.show()
        self._app.processEvents()
        return view

    def test_tape_icon_scale_distinctness_and_no_clipping_across_themes(self) -> None:
        view = self._make_view()
        try:
            for theme_key in (LIGHT, DARK, BLUE):
                view.apply_theme(PALETTES[theme_key])
                self._app.processEvents()

                tape_img = view.tape_btn.icon().pixmap(QSize(20, 20)).toImage()
                eraser_img = view.eraser_btn.icon().pixmap(QSize(20, 20)).toImage()
                shape_img = view.shape_btn.icon().pixmap(QSize(20, 20)).toImage()

                t_box = _alpha_bbox(tape_img)
                e_box = _alpha_bbox(eraser_img)
                s_box = _alpha_bbox(shape_img)
                self.assertIsNotNone(t_box, f"Ícone Tape vazio no tema {theme_key}")
                self.assertIsNotNone(e_box)
                self.assertIsNotNone(s_box)

                t_h = t_box[3] - t_box[1] + 1
                e_h = e_box[3] - e_box[1] + 1
                s_h = s_box[3] - s_box[1] + 1
                self.assertAlmostEqual(t_h, e_h, delta=4, msg=f"Altura Tape vs Borracha ({theme_key})")
                self.assertAlmostEqual(t_h, s_h, delta=4, msg=f"Altura Tape vs Formas ({theme_key})")

                # Sem clipping nas bordas do pixmap
                self.assertGreaterEqual(t_box[0], 0)
                self.assertGreaterEqual(t_box[1], 0)
                self.assertLess(t_box[2], tape_img.width())
                self.assertLess(t_box[3], tape_img.height())

                # Distinto de borracha e formas
                self.assertNotEqual(_image_bytes(tape_img), _image_bytes(eraser_img))
                self.assertNotEqual(_image_bytes(tape_img), _image_bytes(shape_img))
        finally:
            view.close()
            view.deleteLater()

    def test_context_dock_tape_mode_sync_reveal_hide_readonly_and_shortcut(self) -> None:
        view = self._make_view(width=960, height=720)
        try:
            dock = view.context_tool_dock
            view.canvas.setFocus()
            self._app.processEvents()

            # Atalho T ativa ferramenta Tape
            ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_T, Qt.KeyboardModifier.NoModifier)
            self._app.sendEvent(view.canvas, ev)
            self._app.processEvents()

            self.assertEqual(view.canvas.tool, TOOL_TAPE)
            self.assertTrue(view.tape_btn.isChecked())
            self.assertEqual(dock.mode, "tape")
            self.assertTrue(dock.isVisible())
            self.assertLessEqual(dock.height(), 360)

            # 3 espessuras de fita sincronizam com o canvas e ícones P < M < G sem clipping
            bar_heights = []
            for key in ("small", "medium", "large"):
                img = dock.tape_size_btns[key].icon().pixmap(QSize(18, 18)).toImage()
                box = _alpha_bbox(img)
                self.assertIsNotNone(box)
                self.assertGreater(box[1], 0)
                self.assertLess(box[3], img.height() - 1)
                bar_heights.append(box[3] - box[1] + 1)
            self.assertLess(bar_heights[0], bar_heights[1])
            self.assertLess(bar_heights[1], bar_heights[2])

            dock.tape_size_btns["large"].click()
            self._app.processEvents()
            self.assertAlmostEqual(view.canvas.tape_width, TAPE_WIDTH_PRESETS["large"], delta=0.1)
            self.assertTrue(dock.tape_size_btns["large"].isChecked())

            dock.tape_size_btns["small"].click()
            self._app.processEvents()
            self.assertAlmostEqual(view.canvas.tape_width, TAPE_WIDTH_PRESETS["small"], delta=0.1)

            # 5 cores foscas sincronizam com o canvas
            self.assertEqual(len(dock.tape_color_btns), len(TAPE_COLOR_PRESETS))
            dock.tape_color_btns[2].click()
            self._app.processEvents()
            self.assertEqual(view.canvas.tape_color, TAPE_COLOR_PRESETS[2])
            self.assertTrue(dock.tape_color_btns[2].isChecked())

            # Cor customizada via ColorPickerPopover mantém TOOL_TAPE ativo
            dock.tape_custom_color_btn.click()
            self._app.processEvents()
            self.assertTrue(view.color_popover.isVisible())
            self.assertEqual(view._color_popover_mode, "tape")
            view._on_popover_color_changed("#a78bfa")
            self.assertEqual(view.canvas.tape_color, "#a78bfa")
            self.assertEqual(view.canvas.tool, TOOL_TAPE)

            # Botões Mostrar todas / Ocultar todas na página atual
            view.canvas.add_tape(OcclusionTape(id="t1", p0=(40.0, 80.0), p1=(200.0, 80.0)))
            view.canvas.add_tape(OcclusionTape(id="t2", p0=(40.0, 140.0), p1=(200.0, 140.0)))
            dock.tape_reveal_all_btn.click()
            self._app.processEvents()
            self.assertTrue(all(t.revealed for t in view.canvas.tapes()))

            dock.tape_hide_all_btn.click()
            self._app.processEvents()
            self.assertTrue(all(not t.revealed for t in view.canvas.tapes()))

            # Modo somente leitura oculta dock e desabilita tape_btn
            view.set_read_only(True)
            self._app.processEvents()
            self.assertEqual(dock.mode, "hidden")
            self.assertFalse(dock.isVisible())
            self.assertFalse(view.tape_btn.isEnabled())

            # Tradução ao vivo
            i18n.set_language("pt_BR")
            view.retranslate_ui()
            self.assertIn("Fita", view.tape_btn.toolTip())
            self.assertIn("Mostrar todas", dock.tape_reveal_all_btn.toolTip())
        finally:
            view.close()
            view.deleteLater()

    def test_command_palette_exposes_tape_commands_for_active_drawing(self) -> None:
        from PySide6.QtCore import QSettings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            nb = (root / "estudo.taedraw").resolve()
            nb.write_text(dumps_document(), encoding="utf-8")
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)

            win = MainWindow(settings=settings)
            try:
                win.resize(1100, 720)
                win.show()
                win.open_note(nb)
                self._app.processEvents()

                cmds = {c.command_id: c for c in win._build_palette_commands()}
                self.assertIn("draw.tool_tape", cmds)
                self.assertIn("draw.tape_reveal_all", cmds)
                self.assertIn("draw.tape_hide_all", cmds)

                cmds["draw.tool_tape"].callback()
                self._app.processEvents()
                self.assertEqual(win._active_drawing_view().canvas.tool, TOOL_TAPE)
            finally:
                win.close()
                win.deleteLater()


if __name__ == "__main__":
    unittest.main()
