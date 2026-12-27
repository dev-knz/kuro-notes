"""Testes unitários do widget leve FlashcardScratchpad (Commit 1)."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPointingDevice, QTabletEvent
from PySide6.QtWidgets import QApplication

from mdnotes.flashcard_scratchpad import (
    COLOR_ACCENT,
    COLOR_INK,
    COLOR_WARM,
    TOOL_ERASER,
    TOOL_PEN,
    FlashcardScratchpad,
    resolve_scratchpad_colors,
)
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES


def _mouse_event(etype: QEvent.Type, pos: QPointF, buttons: Qt.MouseButton) -> QMouseEvent:
    return QMouseEvent(
        etype,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


_LIVE_DEVICES: list[QPointingDevice] = []


def _get_test_device(pointer_type: QPointingDevice.PointerType) -> QPointingDevice:
    dev = QPointingDevice(
        "TestStylus",
        1 if pointer_type == QPointingDevice.PointerType.Pen else 2,
        QPointingDevice.DeviceType.Stylus,
        pointer_type,
        QPointingDevice.Capability.Position | QPointingDevice.Capability.Pressure,
        1,
        1,
    )
    _LIVE_DEVICES.append(dev)
    return dev


def _tablet_event(
    etype: QEvent.Type,
    pos: QPointF,
    pressure: float,
    *,
    pointer_type: QPointingDevice.PointerType = QPointingDevice.PointerType.Pen,
) -> QTabletEvent:
    dev = _get_test_device(pointer_type)
    return QTabletEvent(
        etype,
        dev,
        pos,
        pos,
        pressure,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        Qt.KeyboardModifier.NoModifier,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton if etype != QEvent.Type.TabletRelease else Qt.MouseButton.NoButton,
    )


class TestFlashcardScratchpad(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_mouse_stroke_eraser_undo_clear_and_render(self) -> None:
        pad = FlashcardScratchpad()
        pad.resize(400, 220)
        pad.show()
        try:
            self.assertTrue(pad.is_empty)
            self.assertEqual(pad.focusPolicy(), Qt.FocusPolicy.NoFocus)

            # Desenha 1º traço com mouse
            pad.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, QPointF(20, 40), Qt.MouseButton.LeftButton))
            pad.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, QPointF(80, 40), Qt.MouseButton.LeftButton))
            pad.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, QPointF(140, 45), Qt.MouseButton.LeftButton))
            pad.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, QPointF(140, 45), Qt.MouseButton.NoButton))
            self.assertEqual(pad.stroke_count, 1)
            self.assertTrue(pad.can_undo)

            # Desenha 2º traço com cor accent
            pad.set_color_key(COLOR_ACCENT)
            pad.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, QPointF(20, 120), Qt.MouseButton.LeftButton))
            pad.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, QPointF(120, 120), Qt.MouseButton.LeftButton))
            pad.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, QPointF(120, 120), Qt.MouseButton.NoButton))
            self.assertEqual(pad.stroke_count, 2)
            self.assertEqual(pad.strokes[1].color_key, COLOR_ACCENT)

            # Renderiza HiDPI sem exceções nos 3 temas e com/sem pauta pontilhada
            for theme_key in (LIGHT, DARK, BLUE):
                pad.apply_theme(PALETTES[theme_key])
                pad.set_show_dots(True)
                self.assertFalse(pad.grab().isNull())
                pad.set_show_dots(False)
                self.assertFalse(pad.grab().isNull())

            # Borracha apaga apenas o 1º traço (y=40) e undo restaura
            pad.set_tool(TOOL_ERASER)
            pad.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, QPointF(80, 42), Qt.MouseButton.LeftButton))
            pad.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, QPointF(80, 42), Qt.MouseButton.NoButton))
            self.assertEqual(pad.stroke_count, 1)
            self.assertEqual(pad.strokes[0].color_key, COLOR_ACCENT)

            self.assertTrue(pad.undo())
            self.assertEqual(pad.stroke_count, 2)

            # Clear limpa tudo
            pad.clear()
            self.assertTrue(pad.is_empty)
            self.assertFalse(pad.can_undo)
        finally:
            pad.close()
            pad.deleteLater()

    def test_tablet_pressure_variation_and_stylus_eraser_tip(self) -> None:
        pad = FlashcardScratchpad()
        pad.resize(400, 220)
        try:
            # Traço com pressão baixa (0.12) vs alta (0.95)
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletPress, QPointF(30, 50), 0.12))
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, QPointF(70, 50), 0.12))
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, QPointF(110, 50), 0.95))
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, QPointF(150, 50), 0.95))
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, QPointF(150, 50), 0.0))

            self.assertEqual(pad.stroke_count, 1)
            widths = [pt.width for pt in pad.strokes[0].points]
            self.assertGreater(max(widths), min(widths))

            # Ponta borracha da stylus apaga mesmo com ferramenta Pen selecionada
            self.assertEqual(pad.tool, TOOL_PEN)
            pad.tabletEvent(
                _tablet_event(
                    QEvent.Type.TabletPress,
                    QPointF(90, 50),
                    0.5,
                    pointer_type=QPointingDevice.PointerType.Eraser,
                )
            )
            pad.tabletEvent(
                _tablet_event(
                    QEvent.Type.TabletRelease,
                    QPointF(90, 50),
                    0.0,
                    pointer_type=QPointingDevice.PointerType.Eraser,
                )
            )
            self.assertEqual(pad.stroke_count, 0)
        finally:
            pad.close()
            pad.deleteLater()

    def test_shortcuts_not_stolen_and_ctrl_z_undoes(self) -> None:
        pad = FlashcardScratchpad()
        try:
            pad.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, QPointF(10, 10), Qt.MouseButton.LeftButton))
            pad.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, QPointF(40, 20), Qt.MouseButton.LeftButton))
            pad.mouseReleaseEvent(_mouse_event(QEvent.Type.MouseButtonRelease, QPointF(40, 20), Qt.MouseButton.NoButton))
            self.assertEqual(pad.stroke_count, 1)

            # Space, 1-4 e Esc devem ser ignorados para propagar aos Flashcards
            for key in (
                Qt.Key.Key_Space,
                Qt.Key.Key_1,
                Qt.Key.Key_2,
                Qt.Key.Key_3,
                Qt.Key.Key_4,
                Qt.Key.Key_Escape,
            ):
                ev = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
                pad.keyPressEvent(ev)
                self.assertFalse(ev.isAccepted(), f"Atalho {key} não deveria ser consumido")

            # Ctrl+Z desfaz traço
            undo_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            pad.keyPressEvent(undo_ev)
            self.assertTrue(undo_ev.isAccepted())
            self.assertEqual(pad.stroke_count, 0)

            # Cores distintas para Slate Blue vs Dark vs Light
            c_light = resolve_scratchpad_colors(PALETTES[LIGHT])
            c_dark = resolve_scratchpad_colors(PALETTES[DARK])
            c_blue = resolve_scratchpad_colors(PALETTES[BLUE])
            self.assertNotEqual(c_blue[COLOR_INK], c_dark[COLOR_INK])
            self.assertNotEqual(c_light[COLOR_WARM], c_dark[COLOR_WARM])
        finally:
            pad.close()
            pad.deleteLater()

    def test_embedded_scratchpad_toolbar_and_three_themes(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget
        from mdnotes.theme import stylesheet

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(960, 720)
            widget.show()
            try:
                deck = widget.store.create_deck("Anatomia")
                widget.store.create_card(deck.id, front="Pergunta 1", back="Resposta 1")
                widget.start_study(deck.id)
                QApplication.processEvents()

                self.assertTrue(widget.is_scratchpad_enabled)
                self.assertTrue(widget.scratchpad_container.isVisible())
                self.assertFalse(widget.scratchpad_undo_btn.isEnabled())
                self.assertFalse(widget.scratchpad_clear_btn.isEnabled())

                # Micro-barra alterna ferramentas, cores e pauta
                widget.scratchpad_eraser_btn.click()
                self.assertEqual(widget.scratchpad.tool, TOOL_ERASER)
                self.assertTrue(widget.scratchpad_eraser_btn.isChecked())
                self.assertFalse(widget.scratchpad_pen_btn.isChecked())

                widget.scratchpad_color_btns[COLOR_ACCENT].click()
                self.assertEqual(widget.scratchpad.tool, TOOL_PEN)
                self.assertEqual(widget.scratchpad.color_key, COLOR_ACCENT)
                self.assertTrue(widget.scratchpad_pen_btn.isChecked())

                widget.scratchpad_dots_btn.click()
                self.assertFalse(widget.scratchpad.show_dots)

                # Stylesheet nos 3 temas com Azul-ardósia distinto de Escuro
                qss_light = stylesheet(PALETTES[LIGHT])
                qss_dark = stylesheet(PALETTES[DARK])
                qss_blue = stylesheet(PALETTES[BLUE])
                for qss in (qss_light, qss_dark, qss_blue):
                    self.assertIn("FlashcardsScratchToggleBtn", qss)
                    self.assertIn("FlashcardsScratchBtn", qss)
                    self.assertIn("FlashcardsScratchDivider", qss)
                self.assertNotEqual(qss_blue, qss_dark)
                self.assertIn("rgba(180, 212, 250, 0.22)", qss_blue)

                for theme_key in (LIGHT, DARK, BLUE):
                    widget.apply_theme(PALETTES[theme_key])
                    QApplication.processEvents()
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
