"""Testes unitários dos atalhos de teclado das ferramentas e slots de cor no canvas."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from mdnotes.drawing import (
    TOOL_ERASER,
    TOOL_HAND,
    TOOL_INSERT_SPACE,
    TOOL_LASER,
    TOOL_LASSO,
    TOOL_PEN,
    TOOL_SELECT,
)
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import dumps_document


class DrawingToolShortcutsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "atalhos.taedraw"
        self.path.write_text(dumps_document(background="blank"), encoding="utf-8")

        self.view = DrawingView()
        self.view.resize(1100, 720)
        self.view.show()
        self.view.load_file(self.path)
        self.view.canvas.setFocus()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.view.close()
        self._tmp.cleanup()

    def _press(self, key: Qt.Key, modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier) -> None:
        ev = QKeyEvent(QKeyEvent.Type.KeyPress, key, modifiers)
        self.app.sendEvent(self.view.canvas, ev)
        self.app.processEvents()

    def test_single_key_tool_binds_switch_tools(self) -> None:
        cases = [
            (Qt.Key.Key_E, TOOL_ERASER, self.view.eraser_btn),
            (Qt.Key.Key_L, TOOL_LASSO, self.view.lasso_btn),
            (Qt.Key.Key_K, TOOL_LASER, self.view.laser_btn),
            (Qt.Key.Key_H, TOOL_HAND, self.view.hand_btn),
            (Qt.Key.Key_V, TOOL_SELECT, self.view.select_btn),
            (Qt.Key.Key_I, TOOL_INSERT_SPACE, self.view.insert_space_btn),
            (Qt.Key.Key_P, TOOL_PEN, self.view.pen_btn),
            (Qt.Key.Key_E, TOOL_ERASER, self.view.eraser_btn),
            (Qt.Key.Key_B, TOOL_PEN, self.view.pen_btn),
        ]
        for key, expected_tool, btn in cases:
            self._press(key)
            self.assertEqual(self.view.canvas.tool, expected_tool)
            self.assertTrue(btn.isChecked())

    def test_number_keys_switch_color_slots(self) -> None:
        keys = [
            Qt.Key.Key_1,
            Qt.Key.Key_2,
            Qt.Key.Key_3,
            Qt.Key.Key_4,
            Qt.Key.Key_5,
            Qt.Key.Key_6,
        ]
        for idx, key in enumerate(keys):
            self._press(key)
            self.assertEqual(self.view._active_color_slot, idx)
            self.assertTrue(self.view.color_slot_buttons[idx].isChecked())

    def test_modifiers_do_not_trigger_single_key_tool_binds(self) -> None:
        self.view.set_tool(TOOL_PEN)
        self._press(Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.view.canvas.tool, TOOL_PEN)
        self._press(Qt.Key.Key_L, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.view.canvas.tool, TOOL_PEN)

    def test_text_input_focus_blocks_tool_and_color_binds(self) -> None:
        self.view.set_tool(TOOL_PEN)
        self.view.select_color_slot(0)

        # Quando o campo inline de salto de página está focado, digitar não troca ferramenta nem cor
        self.view.start_page_jump()
        self.view.page_jump_input.setFocus()
        self.app.processEvents()
        self.assertTrue(self.view._is_text_input_focused())

        for key in (Qt.Key.Key_E, Qt.Key.Key_L, Qt.Key.Key_K, Qt.Key.Key_3):
            ev = QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(self.view.page_jump_input, ev)
        self.app.processEvents()

        self.assertEqual(self.view.canvas.tool, TOOL_PEN)
        self.assertEqual(self.view._active_color_slot, 0)

    def test_tooltips_document_shortcuts(self) -> None:
        self.assertIn("(P or B)", self.view.pen_btn.toolTip())
        self.assertIn("(E)", self.view.eraser_btn.toolTip())
        self.assertIn("(L)", self.view.lasso_btn.toolTip())
        self.assertIn("(K)", self.view.laser_btn.toolTip())
        self.assertIn("(H)", self.view.hand_btn.toolTip())
        self.assertIn("(V", self.view.select_btn.toolTip())
        self.assertIn("(I)", self.view.insert_space_btn.toolTip())
        for idx, btn in enumerate(self.view.color_slot_buttons, start=1):
            self.assertIn(f"({idx}", btn.toolTip())


if __name__ == "__main__":
    unittest.main()
