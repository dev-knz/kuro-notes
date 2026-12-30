"""Testes unitários do widget leve FlashcardScratchpad (Commit 1)."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPointingDevice, QTabletEvent, QWheelEvent
from PySide6.QtWidgets import QApplication

from mdnotes.flashcard_scratchpad import (
    COLOR_ACCENT,
    COLOR_INK,
    COLOR_WARM,
    DEFAULT_MIN_HEIGHT,
    EXPANDED_MIN_HEIGHT,
    MAX_ZOOM,
    MIN_ZOOM,
    TOOL_ERASER,
    TOOL_PEN,
    FlashcardScratchpad,
    resolve_scratchpad_colors,
)
from mdnotes.theme import BLUE, DARK, LIGHT, PALETTES


def _mouse_event(
    etype: QEvent.Type,
    pos: QPointF,
    buttons: Qt.MouseButton,
    *,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
) -> QMouseEvent:
    return QMouseEvent(
        etype,
        pos,
        pos,
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


def _wheel_event(
    pos: QPointF,
    angle_delta: QPoint,
    *,
    pixel_delta: QPoint | None = None,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QWheelEvent:
    return QWheelEvent(
        pos,
        pos,
        pixel_delta if pixel_delta is not None else QPoint(0, 0),
        angle_delta,
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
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

            # Space, 1-4, D e Esc devem ser ignorados para propagar aos Flashcards
            for key in (
                Qt.Key.Key_Space,
                Qt.Key.Key_1,
                Qt.Key.Key_2,
                Qt.Key.Key_3,
                Qt.Key.Key_4,
                Qt.Key.Key_D,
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

    def test_zoom_pan_logical_precision_fit_and_reset(self) -> None:
        pad = FlashcardScratchpad()
        pad.resize(400, 220)
        pad.show()
        zoom_events: list[float] = []
        pad.zoom_changed.connect(zoom_events.append)
        try:
            # Limites de zoom (0.5 .. 3.0)
            pad.set_zoom(0.1)
            self.assertAlmostEqual(pad.zoom, MIN_ZOOM, places=5)
            pad.set_zoom(9.0)
            self.assertAlmostEqual(pad.zoom, MAX_ZOOM, places=5)
            pad.reset_view()
            self.assertAlmostEqual(pad.zoom, 1.0, places=5)
            self.assertEqual(pad.offset, (0.0, 0.0))
            self.assertGreaterEqual(len(zoom_events), 3)

            # Ctrl+Wheel centrado no cursor mantém o ponto lógico sob o cursor fixo
            cursor = QPointF(160.0, 90.0)
            logical_before = pad.widget_to_logical(cursor)
            wheel_zoom = _wheel_event(
                cursor,
                QPoint(0, 120),
                modifiers=Qt.KeyboardModifier.ControlModifier,
            )
            pad.wheelEvent(wheel_zoom)
            self.assertTrue(wheel_zoom.isAccepted())
            self.assertGreater(pad.zoom, 1.0)
            logical_after = pad.widget_to_logical(cursor)
            self.assertAlmostEqual(logical_before.x(), logical_after.x(), places=3)
            self.assertAlmostEqual(logical_before.y(), logical_after.y(), places=3)

            # Pan com botão do meio não cria traços
            ox0, oy0 = pad.offset
            pad.mousePressEvent(
                _mouse_event(
                    QEvent.Type.MouseButtonPress,
                    QPointF(100, 80),
                    Qt.MouseButton.MiddleButton,
                    button=Qt.MouseButton.MiddleButton,
                )
            )
            pad.mouseMoveEvent(
                _mouse_event(
                    QEvent.Type.MouseMove,
                    QPointF(145, 110),
                    Qt.MouseButton.MiddleButton,
                    button=Qt.MouseButton.MiddleButton,
                )
            )
            pad.mouseReleaseEvent(
                _mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    QPointF(145, 110),
                    Qt.MouseButton.NoButton,
                    button=Qt.MouseButton.MiddleButton,
                )
            )
            self.assertEqual(pad.stroke_count, 0)
            self.assertAlmostEqual(pad.offset[0], ox0 + 45.0, places=3)
            self.assertAlmostEqual(pad.offset[1], oy0 + 30.0, places=3)

            # Wheel sem Ctrl e Shift+Wheel fazem pan sem criar traços
            ox1, oy1 = pad.offset
            pad.wheelEvent(_wheel_event(QPointF(200, 100), QPoint(0, -120)))
            self.assertLess(pad.offset[1], oy1)
            pad.wheelEvent(
                _wheel_event(
                    QPointF(200, 100),
                    QPoint(0, 120),
                    modifiers=Qt.KeyboardModifier.ShiftModifier,
                )
            )
            self.assertGreater(pad.offset[0], ox1)
            self.assertEqual(pad.stroke_count, 0)

            # Precisão de desenho e borracha com zoom != 1.0 e offset != (0, 0)
            pad.reset_view()
            pad.set_zoom(2.0, anchor=QPointF(0.0, 0.0))
            pad.pan_by(40.0, -20.0)
            # Tela (140, 80) -> lógico ((140-40)/2, (80+20)/2) = (50, 50)
            pad.mousePressEvent(
                _mouse_event(QEvent.Type.MouseButtonPress, QPointF(140, 80), Qt.MouseButton.LeftButton)
            )
            pad.mouseMoveEvent(
                _mouse_event(QEvent.Type.MouseMove, QPointF(240, 80), Qt.MouseButton.LeftButton)
            )
            pad.mouseReleaseEvent(
                _mouse_event(QEvent.Type.MouseButtonRelease, QPointF(240, 80), Qt.MouseButton.NoButton)
            )
            self.assertEqual(pad.stroke_count, 1)
            p_start = pad.strokes[0].points[0]
            self.assertAlmostEqual(p_start.x, 50.0, delta=2.0)
            self.assertAlmostEqual(p_start.y, 50.0, delta=2.0)

            # Renderização em zoom/pan diferente do padrão
            self.assertFalse(pad.grab().isNull())

            # Borracha no mesmo ponto lógico (via outra vista zoom/pan) apaga o traço com precisão
            pad.set_tool(TOOL_ERASER)
            pad.set_zoom(1.5, anchor=QPointF(0.0, 0.0))
            pad.pan_by(-30.0, 15.0)
            hit_widget = pad.logical_to_widget(QPointF(p_start.x, p_start.y))
            pad.mousePressEvent(
                _mouse_event(QEvent.Type.MouseButtonPress, hit_widget, Qt.MouseButton.LeftButton)
            )
            pad.mouseReleaseEvent(
                _mouse_event(QEvent.Type.MouseButtonRelease, hit_widget, Qt.MouseButton.NoButton)
            )
            self.assertEqual(pad.stroke_count, 0)

            # Desfaz para restaurar e testa fit_to_strokes()
            self.assertTrue(pad.undo())
            self.assertEqual(pad.stroke_count, 1)
            pad.pan_by(500.0, 400.0)
            self.assertTrue(pad.fit_to_strokes())
            fitted_pt = pad.logical_to_widget(QPointF(p_start.x, p_start.y))
            self.assertGreaterEqual(fitted_pt.x(), 0.0)
            self.assertLessEqual(fitted_pt.x(), float(pad.width()))
            self.assertGreaterEqual(fitted_pt.y(), 0.0)
            self.assertLessEqual(fitted_pt.y(), float(pad.height()))

            # Altura expandida e clear() reseta zoom, offset e altura expandida
            pad.set_expanded(True)
            self.assertTrue(pad.is_expanded)
            self.assertEqual(pad.minimumHeight(), EXPANDED_MIN_HEIGHT)

            pad.clear()
            self.assertTrue(pad.is_empty)
            self.assertAlmostEqual(pad.zoom, 1.0, places=5)
            self.assertEqual(pad.offset, (0.0, 0.0))
            self.assertFalse(pad.is_expanded)
            self.assertEqual(pad.minimumHeight(), DEFAULT_MIN_HEIGHT)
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


class TestFlashcardScratchpadReviewFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    @staticmethod
    def _draw_stroke(pad: FlashcardScratchpad, y: float = 40.0) -> None:
        pad.mousePressEvent(
            _mouse_event(QEvent.Type.MouseButtonPress, QPointF(24, y), Qt.MouseButton.LeftButton)
        )
        pad.mouseMoveEvent(
            _mouse_event(QEvent.Type.MouseMove, QPointF(96, y + 6), Qt.MouseButton.LeftButton)
        )
        pad.mouseMoveEvent(
            _mouse_event(QEvent.Type.MouseMove, QPointF(160, y), Qt.MouseButton.LeftButton)
        )
        pad.mouseReleaseEvent(
            _mouse_event(QEvent.Type.MouseButtonRelease, QPointF(160, y), Qt.MouseButton.NoButton)
        )

    def test_front_to_back_keeps_sketch_below_answer_and_auto_clears_on_advance(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(960, 740)
            widget.show()
            try:
                deck = widget.store.create_deck("Fisiologia")
                c1 = widget.store.create_card(
                    deck.id,
                    front="Qual é o valor normal do pH arterial?",
                    back="Entre 7,35 e 7,45.",
                )
                c2 = widget.store.create_card(
                    deck.id,
                    front="O que faz a bomba Na+/K+ ATPase?",
                    back="Bombeia 3 Na+ para fora e 2 K+ para dentro.",
                )
                before_snapshot = [
                    (c.id, c.front, c.back, c.tags) for c in widget.store.list_cards(deck_id=deck.id)
                ]

                widget.start_study(deck.id)
                QApplication.processEvents()
                self.assertEqual(widget.current_card.id, c1.id)
                self.assertFalse(widget.is_answer_revealed)

                # 1) Rabisca na frente
                self._draw_stroke(widget.scratchpad, y=36.0)
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                self.assertTrue(widget.scratchpad_undo_btn.isEnabled())
                self.assertTrue(widget.scratchpad_clear_btn.isEnabled())

                # 2) Revela resposta via Space: rascunho permanece visível e abaixo do texto do verso
                space_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(space_ev)
                QApplication.processEvents()

                self.assertTrue(space_ev.isAccepted())
                self.assertTrue(widget.is_answer_revealed)
                self.assertTrue(widget.back_label.isVisible())
                self.assertTrue(widget.scratchpad_container.isVisible())
                self.assertEqual(widget.scratchpad.stroke_count, 1)

                # Sem sobreposição com o texto da resposta (verso fica acima do scratchpad)
                back_bottom = widget.back_section.geometry().bottom()
                pad_top = widget.scratchpad_container.geometry().top()
                self.assertGreaterEqual(pad_top, back_bottom)

                # 3) Avalia card com tecla '3' (Good) -> avança para c2 e limpa rascunho automaticamente
                rate_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_3, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(rate_ev)
                QApplication.processEvents()

                self.assertTrue(rate_ev.isAccepted())
                self.assertEqual(widget.current_card.id, c2.id)
                self.assertTrue(widget.scratchpad.is_empty)
                self.assertFalse(widget.scratchpad_undo_btn.isEnabled())

                # 4) Rabisca no c2 e volta para < Decks (Esc) -> limpa automaticamente
                self._draw_stroke(widget.scratchpad, y=50.0)
                self.assertEqual(widget.scratchpad.stroke_count, 1)

                esc_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(esc_ev)
                QApplication.processEvents()

                self.assertTrue(esc_ev.isAccepted())
                self.assertFalse(widget.is_studying)
                self.assertTrue(widget.scratchpad.is_empty)

                # Schema e conteúdo dos cards permanecem intactos (rascunho é puramente efêmero)
                after_snapshot = [
                    (c.id, c.front, c.back, c.tags) for c in widget.store.list_cards(deck_id=deck.id)
                ]
                self.assertEqual(before_snapshot, after_snapshot)
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_toggle_shortcut_ctrl_z_and_i18n_parity(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes import i18n
        from mdnotes.flashcards.widget import FlashcardsWidget

        prev_lang = i18n.get_language()
        scratch_keys = (
            "flashcards.scratchpad.toggle",
            "flashcards.scratchpad.toggle_tooltip",
            "flashcards.scratchpad.pen_tooltip",
            "flashcards.scratchpad.eraser_tooltip",
            "flashcards.scratchpad.dots_tooltip",
            "flashcards.scratchpad.undo_tooltip",
            "flashcards.scratchpad.clear_tooltip",
            "flashcards.scratchpad.color.ink",
            "flashcards.scratchpad.color.accent",
            "flashcards.scratchpad.color.warm",
        )
        en_dict = i18n.TRANSLATIONS[i18n.LANG_EN]
        pt_dict = i18n.TRANSLATIONS[i18n.LANG_PT_BR]
        for key in scratch_keys:
            self.assertIn(key, en_dict)
            self.assertIn(key, pt_dict)
            self.assertTrue(en_dict[key].strip())
            self.assertTrue(pt_dict[key].strip())
        # Paridade geral en/pt_BR
        self.assertEqual(set(en_dict.keys()), set(pt_dict.keys()))

        # Garante ausência de vazamento PT-BR nas chaves em inglês
        for key in scratch_keys:
            val = en_dict[key].lower()
            for pt_word in ("rascunho", "borracha", "caneta", "desfazer", "limpar", "pauta", "tinta"):
                self.assertNotIn(pt_word, val)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(960, 720)
            widget.show()
            try:
                deck = widget.store.create_deck("Química")
                widget.store.create_card(deck.id, front="H2O", back="Água")
                widget.start_study(deck.id)
                QApplication.processEvents()

                # Desenha e usa Ctrl+Z no FlashcardsWidget para desfazer
                self._draw_stroke(widget.scratchpad, y=42.0)
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                undo_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier
                )
                widget.keyPressEvent(undo_ev)
                self.assertTrue(undo_ev.isAccepted())
                self.assertEqual(widget.scratchpad.stroke_count, 0)

                # Atalho D desativa e reativa o rascunho preservando visibilidade
                d_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_D, Qt.KeyboardModifier.NoModifier)
                widget.keyPressEvent(d_ev)
                QApplication.processEvents()
                self.assertTrue(d_ev.isAccepted())
                self.assertFalse(widget.is_scratchpad_enabled)
                self.assertFalse(widget.scratchpad_container.isVisible())
                self.assertFalse(widget.scratchpad_toggle_btn.isChecked())

                widget.scratchpad_toggle_btn.click()
                QApplication.processEvents()
                self.assertTrue(widget.is_scratchpad_enabled)
                self.assertTrue(widget.scratchpad_container.isVisible())

                # Retranslate ao vivo en <-> pt_BR
                i18n.set_language(i18n.LANG_EN)
                widget.retranslate_ui()
                self.assertEqual(widget.scratchpad_toggle_btn.text(), "Sketch")
                self.assertEqual(widget.scratchpad_eraser_btn.toolTip(), "Eraser")
                self.assertEqual(widget.scratchpad_clear_btn.toolTip(), "Clear scratchpad")

                i18n.set_language(i18n.LANG_PT_BR)
                widget.retranslate_ui()
                self.assertEqual(widget.scratchpad_toggle_btn.text(), "Rascunho")
                self.assertEqual(widget.scratchpad_eraser_btn.toolTip(), "Borracha")
                self.assertEqual(widget.scratchpad_clear_btn.toolTip(), "Limpar rascunho")
            finally:
                i18n.set_language(prev_lang)
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_widen_sketch_card_zoom_controls_expand_and_i18n(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes import i18n
        from mdnotes.flashcards.widget import FlashcardsWidget
        from mdnotes.theme import stylesheet

        prev_lang = i18n.get_language()
        zoom_expand_keys = (
            "flashcards.scratchpad.zoom_out_tooltip",
            "flashcards.scratchpad.zoom_in_tooltip",
            "flashcards.scratchpad.zoom_reset_tooltip",
            "flashcards.scratchpad.expand_tooltip",
            "flashcards.scratchpad.collapse_tooltip",
        )
        en_dict = i18n.TRANSLATIONS[i18n.LANG_EN]
        pt_dict = i18n.TRANSLATIONS[i18n.LANG_PT_BR]
        for key in zoom_expand_keys:
            self.assertIn(key, en_dict)
            self.assertIn(key, pt_dict)
            for pt_word in ("expandir", "restaurar", "diminuir", "aumentar", "redefinir", "escrita"):
                self.assertNotIn(pt_word, en_dict[key].lower())
        self.assertEqual(set(en_dict.keys()), set(pt_dict.keys()))

        for theme_key in (LIGHT, DARK, BLUE):
            qss = stylesheet(PALETTES[theme_key])
            self.assertIn("FlashcardsScratchZoomBtn", qss)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(1280, 820)
            widget.show()
            try:
                deck = widget.store.create_deck("Direito Administrativo")
                widget.store.create_card(deck.id, front="O que é LIMPE?", back="Legalidade, Impessoalidade, Moralidade, Publicidade e Eficiência.")
                widget.store.create_card(deck.id, front="Art. 37 CF?", back="Princípios da Administração Pública.")
                widget.start_study(deck.id)
                QApplication.processEvents()

                # 1) Card mais largo com Sketch ligado vs desligado
                width_with_sketch = widget.study_card_frame.width()
                self.assertGreater(widget.study_card_frame.maximumWidth(), 720)

                widget.set_scratchpad_enabled(False)
                QApplication.processEvents()
                width_without_sketch = widget.study_card_frame.width()
                self.assertEqual(widget.study_card_frame.maximumWidth(), 720)
                self.assertGreater(width_with_sketch, width_without_sketch)

                widget.set_scratchpad_enabled(True)
                QApplication.processEvents()
                self.assertGreater(widget.study_card_frame.width(), width_without_sketch)

                # 2) Controles de zoom (+, -, 100%) atualizam o indicador ao vivo
                self.assertEqual(widget.scratchpad_zoom_reset_btn.text(), "100%")
                widget.scratchpad_zoom_in_btn.click()
                self.assertEqual(widget.scratchpad_zoom_reset_btn.text(), "120%")
                widget.scratchpad_zoom_out_btn.click()
                self.assertEqual(widget.scratchpad_zoom_reset_btn.text(), "100%")

                # Ctrl+= via keyPressEvent
                ctrl_plus = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier
                )
                widget.keyPressEvent(ctrl_plus)
                self.assertTrue(ctrl_plus.isAccepted())
                self.assertGreater(widget.scratchpad.zoom, 1.0)
                self.assertNotEqual(widget.scratchpad_zoom_reset_btn.text(), "100%")

                # Clique no rótulo 100% reseta zoom/pan
                widget.scratchpad.pan_by(35.0, -25.0)
                widget.scratchpad_zoom_reset_btn.click()
                self.assertEqual(widget.scratchpad_zoom_reset_btn.text(), "100%")
                self.assertEqual(widget.scratchpad.offset, (0.0, 0.0))

                # 3) Modo Expand aumenta área útil e mantém BACK + botões de ação acessíveis
                compact_min_h = widget.scratchpad_container.minimumHeight()
                self._draw_stroke(widget.scratchpad, y=44.0)
                widget.scratchpad_expand_btn.click()
                QApplication.processEvents()
                self.assertTrue(widget.is_scratchpad_expanded)
                self.assertGreater(widget.scratchpad_container.minimumHeight(), compact_min_h)
                self.assertTrue(widget.action_stack.isVisible())

                widget.reveal_answer()
                QApplication.processEvents()
                self.assertTrue(widget.back_label.isVisible())
                self.assertTrue(widget.scratchpad_container.isVisible())
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                self.assertGreaterEqual(
                    widget.scratchpad_container.geometry().top(),
                    widget.back_section.geometry().bottom(),
                )
                self.assertTrue(widget.action_stack.isVisible())

                # 4) Avançar para o próximo card reseta zoom, pan, expansão e traços
                widget.scratchpad_zoom_in_btn.click()
                widget.scratchpad.pan_by(20.0, 15.0)
                rate_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_3, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(rate_ev)
                QApplication.processEvents()

                self.assertTrue(widget.scratchpad.is_empty)
                self.assertAlmostEqual(widget.scratchpad.zoom, 1.0, places=5)
                self.assertEqual(widget.scratchpad_zoom_reset_btn.text(), "100%")
                self.assertEqual(widget.scratchpad.offset, (0.0, 0.0))
                self.assertFalse(widget.is_scratchpad_expanded)
                self.assertFalse(widget.scratchpad_expand_btn.isChecked())

                # 5) Retranslate en <-> pt_BR
                i18n.set_language(i18n.LANG_EN)
                widget.retranslate_ui()
                self.assertEqual(widget.scratchpad_expand_btn.toolTip(), "Expand writing area")
                self.assertIn("Zoom in", widget.scratchpad_zoom_in_btn.toolTip())

                i18n.set_language(i18n.LANG_PT_BR)
                widget.retranslate_ui()
                self.assertEqual(widget.scratchpad_expand_btn.toolTip(), "Expandir área de escrita")
                self.assertIn("Aumentar zoom", widget.scratchpad_zoom_in_btn.toolTip())
            finally:
                i18n.set_language(prev_lang)
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_expand_fullscreen_focus_mode_desktop_geometry_and_two_stage_esc(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes import i18n
        from mdnotes.flashcards.widget import FlashcardsWidget

        prev_lang = i18n.get_language()
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(1440, 900)
            widget.show()
            try:
                deck = widget.store.create_deck("Física")
                widget.store.create_card(deck.id, front="2ª Lei de Newton", back="F = m · a")
                widget.store.create_card(deck.id, front="Energia cinética", back="Ec = 1/2 m v²")
                widget.start_study(deck.id)
                QApplication.processEvents()

                # Geometria real em desktop antes de expandir
                normal_card_w = widget.study_card_frame.width()
                normal_pad_w = widget.scratchpad.width()
                normal_pad_h = widget.scratchpad.height()
                self.assertTrue(widget.study_header_bar.isVisible())
                self.assertLessEqual(normal_card_w, 1140)

                # Rabisca um traço e aplica zoom 50% para validar renderização da pauta
                self._draw_stroke(widget.scratchpad, y=48.0)
                widget.scratchpad.set_zoom(0.5)
                self.assertFalse(widget.scratchpad.grab().isNull())

                # 1) Clicar em Expand aumenta DE FATO largura e altura renderizadas do scratchpad
                widget.scratchpad_expand_btn.click()
                QApplication.processEvents()

                self.assertTrue(widget.is_scratchpad_expanded)
                self.assertFalse(widget.study_header_bar.isVisible())
                self.assertGreater(widget.study_card_frame.width(), normal_card_w)
                self.assertGreater(widget.study_card_frame.width(), 1300)
                self.assertGreater(widget.scratchpad.width(), normal_pad_w)
                self.assertGreater(widget.scratchpad.height(), normal_pad_h)
                self.assertTrue(widget.action_stack.isVisible())
                self.assertEqual(widget.scratchpad.stroke_count, 1)

                # 2) Primeiro Esc sai do modo expandido mantendo estudo ativo e traços intactos
                esc1 = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(esc1)
                QApplication.processEvents()

                self.assertTrue(esc1.isAccepted())
                self.assertTrue(widget.is_studying)
                self.assertFalse(widget.is_scratchpad_expanded)
                self.assertFalse(widget.scratchpad_expand_btn.isChecked())
                self.assertTrue(widget.study_header_bar.isVisible())
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                self.assertLessEqual(widget.study_card_frame.width(), 1140)
                # Contadores do cabeçalho sem clipping
                self.assertGreaterEqual(
                    widget.study_remaining_label.width(),
                    widget.study_remaining_label.sizeHint().width(),
                )
                self.assertTrue(widget.study_progress_bar.isVisible())

                # 3) Segundo Esc (fora do modo expandido) volta para < Decks e limpa rascunho
                esc2 = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(esc2)
                QApplication.processEvents()

                self.assertTrue(esc2.isAccepted())
                self.assertFalse(widget.is_studying)
                self.assertTrue(widget.scratchpad.is_empty)

                # 4) Idiomas e 3 temas consistentes após o ciclo expand/minimize
                for lang in (i18n.LANG_EN, i18n.LANG_PT_BR):
                    i18n.set_language(lang)
                    widget.retranslate_ui()
                for theme_key in (LIGHT, DARK, BLUE):
                    widget.apply_theme(PALETTES[theme_key])
                    QApplication.processEvents()
            finally:
                i18n.set_language(prev_lang)
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_kamvas_dial_wheel_zoom_uinput_race_card_forward_and_shortcuts(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from mdnotes.flashcards.widget import FlashcardsWidget

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(1200, 800)
            widget.show()
            try:
                deck = widget.store.create_deck("Kamvas")
                widget.store.create_card(deck.id, front="Pergunta", back="Resposta")
                widget.start_study(deck.id)
                QApplication.processEvents()

                pad = widget.scratchpad
                self.assertEqual(pad.focusPolicy(), Qt.FocusPolicy.NoFocus)

                # 1a) angleDelta padrão (±120)
                ev_std = _wheel_event(
                    QPointF(120, 80),
                    QPoint(0, 120),
                    modifiers=Qt.KeyboardModifier.ControlModifier,
                )
                pad.wheelEvent(ev_std)
                self.assertTrue(ev_std.isAccepted())
                self.assertGreater(pad.zoom, 1.0)
                pad.reset_view()

                # 1b) Passos fracionados menores que ±120 (±15 e ±40) não truncam para 0
                ev_small_pos = _wheel_event(
                    QPointF(120, 80),
                    QPoint(0, 15),
                    modifiers=Qt.KeyboardModifier.ControlModifier,
                )
                pad.wheelEvent(ev_small_pos)
                self.assertTrue(ev_small_pos.isAccepted())
                self.assertGreater(pad.zoom, 1.0)

                z_after_15 = pad.zoom
                ev_small_neg = _wheel_event(
                    QPointF(120, 80),
                    QPoint(0, -40),
                    modifiers=Qt.KeyboardModifier.ControlModifier,
                )
                pad.wheelEvent(ev_small_neg)
                self.assertLess(pad.zoom, z_after_15)
                pad.reset_view()

                # 1c) Fallback para pixelDelta quando angleDelta for (0, 0)
                ev_pixel = _wheel_event(
                    QPointF(120, 80),
                    QPoint(0, 0),
                    pixel_delta=QPoint(0, 40),
                    modifiers=Qt.KeyboardModifier.ControlModifier,
                )
                pad.wheelEvent(ev_pixel)
                self.assertTrue(ev_pixel.isAccepted())
                self.assertGreater(pad.zoom, 1.0)
                pad.reset_view()

                # 2) Corrida uinput/Wayland: event.modifiers() vazio, mas QGuiApplication.keyboardModifiers() com Ctrl
                ev_uinput = _wheel_event(
                    QPointF(140, 90),
                    QPoint(0, 120),
                    modifiers=Qt.KeyboardModifier.NoModifier,
                )
                with patch(
                    "mdnotes.flashcard_scratchpad.QGuiApplication.keyboardModifiers",
                    return_value=Qt.KeyboardModifier.ControlModifier,
                ):
                    pad.wheelEvent(ev_uinput)
                self.assertTrue(ev_uinput.isAccepted())
                self.assertGreater(pad.zoom, 1.0)
                pad.reset_view()

                # 2b) Ctrl+Wheel sobre study_card_frame encaminha para o scratchpad
                ev_card_wheel = _wheel_event(
                    QPointF(60, 40),
                    QPoint(0, 120),
                    modifiers=Qt.KeyboardModifier.ControlModifier,
                )
                handled = widget.eventFilter(widget.study_card_frame, ev_card_wheel)
                self.assertTrue(handled)
                self.assertGreater(pad.zoom, 1.0)
                pad.reset_view()

                # 3) Atalhos Ctrl+=, Ctrl+-, Ctrl+0 funcionam com scratchpad em NoFocus
                for key, expected_cmp in (
                    (Qt.Key.Key_Equal, "gt"),
                    (Qt.Key.Key_Minus, "eq1"),
                    (Qt.Key.Key_Plus, "gt"),
                    (Qt.Key.Key_0, "eq1"),
                ):
                    ev_k = QKeyEvent(
                        QEvent.Type.KeyPress, key, Qt.KeyboardModifier.ControlModifier
                    )
                    widget.keyPressEvent(ev_k)
                    self.assertTrue(ev_k.isAccepted())
                    if expected_cmp == "gt":
                        self.assertGreater(pad.zoom, 1.0)
                    else:
                        self.assertAlmostEqual(pad.zoom, 1.0, places=4)

                # 4) Atalhos de estudo (Space, 1-4, D, Esc) permanecem preservados
                ev_d = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_D, Qt.KeyboardModifier.NoModifier)
                widget.keyPressEvent(ev_d)
                self.assertFalse(widget.is_scratchpad_enabled)
                widget.keyPressEvent(ev_d)
                self.assertTrue(widget.is_scratchpad_enabled)

                ev_space = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(ev_space)
                self.assertTrue(widget.is_answer_revealed)

                ev_rate = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_3, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(ev_rate)
                self.assertTrue(ev_rate.isAccepted())

                ev_esc = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(ev_esc)
                self.assertFalse(widget.is_studying)
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_tab_switch_preserves_active_card_revealed_face_and_scratchpad(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(1200, 800)
            widget.show()
            try:
                d1 = widget.store.create_deck("Deck A")
                d2 = widget.store.create_deck("Deck B")
                widget.store.create_card(d1.id, front="Q1", back="A1")
                widget.store.create_card(d2.id, front="Q2", back="A2")
                widget.store.create_card(d1.id, front="Q3", back="A3")

                # Sessão unificada (fila embaralhada, onde antes refresh() pulava de card!)
                widget.start_unified_study()
                QApplication.processEvents()
                first_card_id = widget.current_card.id

                # Rabisca na frente, aplica zoom, pan e expandido
                self._draw_stroke(widget.scratchpad, y=42.0)
                widget.scratchpad.set_zoom(1.5)
                widget.scratchpad.pan_by(30.0, -18.0)
                widget.set_scratchpad_expanded(True)
                QApplication.processEvents()

                saved_offset = widget.scratchpad.offset
                saved_zoom = widget.scratchpad.zoom

                # Simula troca de aba flashcards -> notes -> calendar -> flashcards (chama refresh())
                widget.refresh()
                QApplication.processEvents()
                widget.refresh()
                QApplication.processEvents()

                self.assertEqual(widget.current_card.id, first_card_id)
                self.assertFalse(widget.is_answer_revealed)
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                self.assertAlmostEqual(widget.scratchpad.zoom, saved_zoom, places=5)
                self.assertEqual(widget.scratchpad.offset, saved_offset)
                self.assertTrue(widget.is_scratchpad_expanded)

                # Revela verso e simula nova troca de aba -> verso e traços preservados
                widget.reveal_answer()
                QApplication.processEvents()
                self.assertTrue(widget.is_answer_revealed)

                widget.refresh()
                QApplication.processEvents()
                self.assertEqual(widget.current_card.id, first_card_id)
                self.assertTrue(widget.is_answer_revealed)
                self.assertTrue(widget.back_label.isVisible())
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                self.assertAlmostEqual(widget.scratchpad.zoom, saved_zoom, places=5)
                self.assertEqual(widget.scratchpad.offset, saved_offset)

                # Avaliar 1–4 avança para o próximo card e limpa o rascunho
                rate_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_3, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(rate_ev)
                QApplication.processEvents()
                self.assertNotEqual(widget.current_card.id, first_card_id)
                self.assertFalse(widget.is_answer_revealed)
                self.assertTrue(widget.scratchpad.is_empty)
                self.assertAlmostEqual(widget.scratchpad.zoom, 1.0, places=5)
                self.assertEqual(widget.scratchpad.offset, (0.0, 0.0))
                self.assertFalse(widget.is_scratchpad_expanded)
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_expanded_mode_reveals_answer_and_long_resolution_via_button_and_space(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(1440, 900)
            widget.show()
            try:
                deck = widget.store.create_deck("Cálculo")
                long_resolution = "Resolução passo a passo:\n" + "\n".join(
                    f"Passo {i}: integral de x^{i} dx = x^{i + 1} / {i + 1} + C"
                    for i in range(1, 22)
                )
                widget.store.create_card(
                    deck.id,
                    front="Calcule a família de integrais polinomiais.",
                    back=long_resolution,
                )
                widget.store.create_card(
                    deck.id,
                    front="Qual a derivada de sin(x)?",
                    back="cos(x)",
                )
                widget.start_study(deck.id)
                QApplication.processEvents()

                # Caso 1: modo expandido + resolução longa revelada pelo clique no botão Show answer
                widget.scratchpad_expand_btn.click()
                QApplication.processEvents()
                self.assertTrue(widget.is_scratchpad_expanded)
                self._draw_stroke(widget.scratchpad, y=45.0)
                self.assertEqual(widget.scratchpad.stroke_count, 1)

                widget.show_answer_btn.click()
                QApplication.processEvents()

                self.assertTrue(widget.is_answer_revealed)
                self.assertTrue(widget.back_section.isVisible())
                self.assertTrue(widget.back_label.isVisible())
                self.assertGreater(widget.back_scroll_area.height(), 100)
                self.assertGreater(widget.back_label.height(), 0)
                self.assertIn("Passo 1:", widget.back_label.text())
                self.assertGreaterEqual(
                    widget.scratchpad_container.geometry().top(),
                    widget.back_section.geometry().bottom(),
                )
                self.assertGreater(widget.scratchpad.height(), 200)
                self.assertEqual(widget.scratchpad.stroke_count, 1)
                self.assertEqual(widget.action_stack.currentIndex(), 1)
                self.assertTrue(widget.action_stack.isVisible())

                # Avança para o card 2 via tecla '3' (foco não foi roubado pelo clique no botão)
                widget.keyPressEvent(
                    QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_3, Qt.KeyboardModifier.NoModifier)
                )
                QApplication.processEvents()
                self.assertFalse(widget.is_answer_revealed)
                self.assertTrue(widget.scratchpad.is_empty)

                # Caso 2: modo expandido + resposta revelada via tecla Space
                widget.scratchpad_expand_btn.click()
                QApplication.processEvents()
                self._draw_stroke(widget.scratchpad, y=50.0)
                space_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier
                )
                widget.keyPressEvent(space_ev)
                QApplication.processEvents()

                self.assertTrue(space_ev.isAccepted())
                self.assertTrue(widget.is_answer_revealed)
                self.assertTrue(widget.back_section.isVisible())
                self.assertTrue(widget.back_label.isVisible())
                self.assertGreater(widget.back_label.height(), 0)
                self.assertEqual(widget.back_label.text(), "cos(x)")
                self.assertGreaterEqual(
                    widget.scratchpad_container.geometry().top(),
                    widget.back_section.geometry().bottom(),
                )
                self.assertEqual(widget.scratchpad.stroke_count, 1)
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_exit_to_decks_button_in_normal_and_expanded_modes(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes import i18n
        from mdnotes.flashcards.widget import FlashcardsWidget

        prev_lang = i18n.get_language()
        self.assertIn("flashcards.decks_tooltip", i18n.TRANSLATIONS[i18n.LANG_EN])
        self.assertIn("flashcards.decks_tooltip", i18n.TRANSLATIONS[i18n.LANG_PT_BR])
        self.assertEqual(
            set(i18n.TRANSLATIONS[i18n.LANG_EN].keys()),
            set(i18n.TRANSLATIONS[i18n.LANG_PT_BR].keys()),
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.resize(1440, 900)
            widget.show()
            try:
                deck = widget.store.create_deck("História")
                c1 = widget.store.create_card(deck.id, front="Q1", back="A1")
                widget.store.create_card(deck.id, front="Q2", back="A2")
                widget.start_unified_study()
                QApplication.processEvents()

                # Modo normal: back_btn visível, expanded_back_btn oculto
                self.assertTrue(widget.back_btn.isVisible())
                self.assertFalse(widget.expanded_back_btn.isVisible())
                self._draw_stroke(widget.scratchpad, y=40.0)
                widget.back_btn.click()
                QApplication.processEvents()
                self.assertFalse(widget.is_studying)
                self.assertTrue(widget.scratchpad.is_empty)

                # Inicia novamente, avalia 1 card, entra em modo expandido e sai via expanded_back_btn
                widget.start_study(deck.id)
                QApplication.processEvents()
                widget.reveal_answer()
                widget.rate_current_card(3)
                QApplication.processEvents()
                self.assertNotEqual(widget.current_card.id, c1.id)

                widget.scratchpad_expand_btn.click()
                QApplication.processEvents()
                self.assertTrue(widget.is_scratchpad_expanded)
                self.assertFalse(widget.study_header_bar.isVisible())
                self.assertTrue(widget.expanded_back_btn.isVisible())
                self._draw_stroke(widget.scratchpad, y=50.0)

                # Retranslate en <-> pt_BR
                i18n.set_language(i18n.LANG_EN)
                widget.retranslate_ui()
                self.assertEqual(widget.expanded_back_btn.text(), "Decks")
                self.assertIn("decks", widget.expanded_back_btn.toolTip().lower())

                i18n.set_language(i18n.LANG_PT_BR)
                widget.retranslate_ui()
                self.assertEqual(widget.expanded_back_btn.text(), "Baralhos")
                self.assertIn("baralhos", widget.expanded_back_btn.toolTip().lower())

                # 1 clique em expanded_back_btn sai da revisão, restaura cabeçalho e limpa rascunho
                widget.expanded_back_btn.click()
                QApplication.processEvents()
                self.assertFalse(widget.is_studying)
                self.assertFalse(widget.is_scratchpad_expanded)
                self.assertTrue(widget.scratchpad.is_empty)
                # Revisão anterior de c1 permanece salva no banco
                refreshed_c1 = widget.store.get_card(c1.id)
                self.assertTrue(refreshed_c1.repetitions > 0 or refreshed_c1.state != "new")
            finally:
                i18n.set_language(prev_lang)
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_zoom_anchors_to_stylus_hover_and_press_and_switches_back_to_mouse(self) -> None:
        pad = FlashcardScratchpad()
        pad.resize(420, 260)
        pad.show()
        try:
            self.assertTrue(pad.testAttribute(Qt.WidgetAttribute.WA_TabletTracking))
            self.assertTrue(pad.hasMouseTracking())

            # 1) Caneta em HOVER no canto inferior direito (340, 200) — sem criar traço
            stylus_hover = QPointF(340.0, 200.0)
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, stylus_hover, 0.0))
            self.assertEqual(pad.stroke_count, 0)

            logical_under_stylus = pad.widget_to_logical(stylus_hover)
            # Roda Ctrl+Wheel com event.position() em outro lugar (20, 20), simulando mouse parado no Wayland
            stale_mouse_wheel = _wheel_event(
                QPointF(20.0, 20.0),
                QPoint(0, 120),
                modifiers=Qt.KeyboardModifier.ControlModifier,
            )
            pad.wheelEvent(stale_mouse_wheel)
            self.assertGreater(pad.zoom, 1.0)
            after_hover_zoom = pad.widget_to_logical(stylus_hover)
            self.assertAlmostEqual(logical_under_stylus.x(), after_hover_zoom.x(), places=3)
            self.assertAlmostEqual(logical_under_stylus.y(), after_hover_zoom.y(), places=3)

            # 2) Caneta PRESSIONADA em (70, 50) + zoom_in() ancora na ponta da caneta
            stylus_press = QPointF(70.0, 50.0)
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletPress, stylus_press, 0.6))
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, QPointF(90.0, 55.0), 0.7))
            pad.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, QPointF(90.0, 55.0), 0.0))
            tip_pos = QPointF(90.0, 55.0)
            logical_before_in = pad.widget_to_logical(tip_pos)
            pad.zoom_in()
            logical_after_in = pad.widget_to_logical(tip_pos)
            self.assertAlmostEqual(logical_before_in.x(), logical_after_in.x(), places=3)
            self.assertAlmostEqual(logical_before_in.y(), logical_after_in.y(), places=3)

            # clear() não apaga proximidade da caneta ainda sobre a tela
            pad.clear()
            logical_clear_tip = pad.widget_to_logical(tip_pos)
            pad.zoom_in()
            logical_clear_after = pad.widget_to_logical(tip_pos)
            self.assertAlmostEqual(logical_clear_tip.x(), logical_clear_after.x(), places=3)
            self.assertAlmostEqual(logical_clear_tip.y(), logical_clear_after.y(), places=3)

            # 3) Mover o mouse real volta a ancorar o zoom no mouse
            pad.reset_view()
            mouse_pos = QPointF(260.0, 130.0)
            pad.mouseMoveEvent(
                _mouse_event(
                    QEvent.Type.MouseMove,
                    mouse_pos,
                    Qt.MouseButton.NoButton,
                    button=Qt.MouseButton.NoButton,
                )
            )
            logical_mouse_before = pad.widget_to_logical(mouse_pos)
            mouse_wheel = _wheel_event(
                mouse_pos,
                QPoint(0, 120),
                modifiers=Qt.KeyboardModifier.ControlModifier,
            )
            pad.wheelEvent(mouse_wheel)
            logical_mouse_after = pad.widget_to_logical(mouse_pos)
            self.assertAlmostEqual(logical_mouse_before.x(), logical_mouse_after.x(), places=3)
            self.assertAlmostEqual(logical_mouse_before.y(), logical_mouse_after.y(), places=3)
        finally:
            pad.close()
            pad.deleteLater()

    def test_zoom_anchor_ordering_survives_monotonic_clock_tie(self) -> None:
        from unittest.mock import patch

        pad = FlashcardScratchpad()
        pad.resize(420, 260)
        pad.show()
        try:
            # Simula relógio de baixa resolução do Windows retornando o mesmo float
            with patch("mdnotes.flashcard_scratchpad.time.monotonic", return_value=1234.0):
                stylus_pos = QPointF(90.0, 55.0)
                mouse_pos = QPointF(260.0, 130.0)

                # 1) Caneta depois mouse no mesmo tick -> mouse vence
                pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, stylus_pos, 0.0))
                pad.mouseMoveEvent(
                    _mouse_event(
                        QEvent.Type.MouseMove,
                        mouse_pos,
                        Qt.MouseButton.NoButton,
                        button=Qt.MouseButton.NoButton,
                    )
                )
                logical_mouse_before = pad.widget_to_logical(mouse_pos)
                pad.wheelEvent(
                    _wheel_event(
                        mouse_pos,
                        QPoint(0, 120),
                        modifiers=Qt.KeyboardModifier.ControlModifier,
                    )
                )
                logical_mouse_after = pad.widget_to_logical(mouse_pos)
                self.assertAlmostEqual(logical_mouse_before.x(), logical_mouse_after.x(), places=3)
                self.assertAlmostEqual(logical_mouse_before.y(), logical_mouse_after.y(), places=3)

                # 2) Novo evento de caneta no mesmo tick -> caneta volta a vencer
                pad.reset_view()
                pad.tabletEvent(_tablet_event(QEvent.Type.TabletMove, stylus_pos, 0.0))
                logical_stylus_before = pad.widget_to_logical(stylus_pos)
                pad.wheelEvent(
                    _wheel_event(
                        mouse_pos,
                        QPoint(0, 120),
                        modifiers=Qt.KeyboardModifier.ControlModifier,
                    )
                )
                logical_stylus_after = pad.widget_to_logical(stylus_pos)
                self.assertAlmostEqual(logical_stylus_before.x(), logical_stylus_after.x(), places=3)
                self.assertAlmostEqual(logical_stylus_before.y(), logical_stylus_after.y(), places=3)
        finally:
            pad.close()
            pad.deleteLater()

    def test_collapsible_corner_minimap_pan_zoom_themes_and_i18n(self) -> None:
        from mdnotes import i18n
        from mdnotes.theme import stylesheet

        prev_lang = i18n.get_language()
        minimap_keys = (
            "flashcards.scratchpad.minimap_toggle_tooltip",
            "flashcards.scratchpad.minimap_show_tooltip",
            "flashcards.scratchpad.minimap_hide_tooltip",
        )
        en_dict = i18n.TRANSLATIONS[i18n.LANG_EN]
        pt_dict = i18n.TRANSLATIONS[i18n.LANG_PT_BR]
        for key in minimap_keys:
            self.assertIn(key, en_dict)
            self.assertIn(key, pt_dict)
            for pt_word in ("minimapa", "mostrar", "ocultar", "alternar"):
                self.assertNotIn(pt_word, en_dict[key].lower())
        self.assertEqual(set(en_dict.keys()), set(pt_dict.keys()))

        qss_light = stylesheet(PALETTES[LIGHT])
        qss_dark = stylesheet(PALETTES[DARK])
        qss_blue = stylesheet(PALETTES[BLUE])
        for qss in (qss_light, qss_dark, qss_blue):
            self.assertIn("FlashcardsScratchMinimap", qss)
            self.assertIn("FlashcardsScratchMinimapToggle", qss)
            self.assertIn("FlashcardsScratchMinimapZoomBtn", qss)
        self.assertIn("rgba(43, 70, 108, 0.94)", qss_blue)
        self.assertNotEqual(qss_blue, qss_dark)

        pad = FlashcardScratchpad()
        pad.resize(640, 360)
        pad.show()
        try:
            # Começa recolhido e com botão oculto no zoom padrão (100%) e NoFocus
            self.assertFalse(pad.is_minimap_visible)
            self.assertFalse(pad.minimap_panel.isVisible())
            self.assertFalse(pad.minimap_toggle_btn.isVisible())
            self.assertEqual(pad.minimap_toggle_btn.focusPolicy(), Qt.FocusPolicy.NoFocus)
            self.assertEqual(pad.minimap_panel.focusPolicy(), Qt.FocusPolicy.NoFocus)

            # Ao dar zoom ou pan, o botão do minimapa aparece; ao resetar para 100%, volta a sumir
            pad.zoom_in()
            QApplication.processEvents()
            self.assertTrue(pad.minimap_toggle_btn.isVisible())
            pad.reset_view()
            QApplication.processEvents()
            self.assertFalse(pad.minimap_toggle_btn.isVisible())

            # Alterna abertura pelo botão de mapa
            pad.minimap_toggle_btn.click()
            QApplication.processEvents()
            self.assertTrue(pad.is_minimap_visible)
            self.assertTrue(pad.minimap_panel.isVisible())
            self.assertTrue(pad.minimap_toggle_btn.isVisible())

            # Botões + / - dentro do minimapa alteram zoom e retângulo proporcional do viewport
            vp_1x = pad.minimap_viewport_rect()
            pad.minimap_panel.zoom_in_btn.click()
            pad.minimap_panel.zoom_in_btn.click()
            QApplication.processEvents()
            self.assertGreater(pad.zoom, 1.3)
            vp_zoomed = pad.minimap_viewport_rect()
            self.assertLess(vp_zoomed.width(), vp_1x.width())
            self.assertLess(vp_zoomed.height(), vp_1x.height())

            pad.minimap_panel.zoom_out_btn.click()
            self.assertLess(pad.zoom, 1.44)

            # Clique e arraste dentro do minimapa altera pan (offset) sem criar traços
            offset_before = pad.offset
            pad.minimap_panel.mousePressEvent(
                _mouse_event(
                    QEvent.Type.MouseButtonPress,
                    QPointF(26.0, 22.0),
                    Qt.MouseButton.LeftButton,
                )
            )
            pad.minimap_panel.mouseMoveEvent(
                _mouse_event(
                    QEvent.Type.MouseMove,
                    QPointF(104.0, 82.0),
                    Qt.MouseButton.LeftButton,
                )
            )
            pad.minimap_panel.mouseReleaseEvent(
                _mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    QPointF(104.0, 82.0),
                    Qt.MouseButton.NoButton,
                )
            )
            self.assertEqual(pad.stroke_count, 0)
            self.assertNotEqual(pad.offset, offset_before)

            # Desenha traço, renderiza nos 3 temas (normal e expandido) e apaga
            self._draw_stroke(pad, y=60.0)
            self.assertEqual(pad.stroke_count, 1)
            for expanded in (False, True):
                pad.set_expanded(expanded)
                for theme_key in (LIGHT, DARK, BLUE):
                    pad.apply_theme(PALETTES[theme_key])
                    self.assertFalse(pad.minimap_panel.grab().isNull())

            pad.undo()
            self.assertEqual(pad.stroke_count, 0)
            self.assertFalse(pad.minimap_panel.grab().isNull())

            # Retranslate en <-> pt_BR
            i18n.set_language(i18n.LANG_EN)
            pad.retranslate_ui()
            self.assertEqual(pad.minimap_toggle_btn.toolTip(), "Hide minimap")

            i18n.set_language(i18n.LANG_PT_BR)
            pad.retranslate_ui()
            self.assertEqual(pad.minimap_toggle_btn.toolTip(), "Ocultar minimapa")

            # Recolhe novamente
            pad.minimap_toggle_btn.click()
            self.assertFalse(pad.is_minimap_visible)
            self.assertFalse(pad.minimap_panel.isVisible())
        finally:
            i18n.set_language(prev_lang)
            pad.close()
            pad.deleteLater()

    def test_minimap_drag_no_runaway_grab_offset_bounds_and_zoom_btn_safety(self) -> None:
        import math

        pad = FlashcardScratchpad()
        pad.resize(640, 360)
        pad.show()
        try:
            self._draw_stroke(pad, y=80.0)
            pad.set_minimap_visible(True)
            pad.set_zoom(2.0)
            QApplication.processEvents()

            mm = pad.minimap_panel
            _sheet0, _vp0, _w0, scale_before, _ox0, _oy0 = mm._compute_mapping()

            # 1) Clique DENTRO do retângulo do viewport preserva ponto de agarre (sem pulo!)
            vp_rect = pad.minimap_viewport_rect()
            grab_pt = QPointF(vp_rect.center().x() + 4.0, vp_rect.center().y() - 3.0)
            offset_before_click = pad.offset
            mm.mousePressEvent(
                _mouse_event(QEvent.Type.MouseButtonPress, grab_pt, Qt.MouseButton.LeftButton)
            )
            self.assertAlmostEqual(pad.offset[0], offset_before_click[0], places=4)
            self.assertAlmostEqual(pad.offset[1], offset_before_click[1], places=4)

            # 2) Arraste para direita e baixo move o viewport na mesma direção (cx/cy crescem)
            center_before = pad.widget_to_logical(QPointF(pad.width() * 0.5, pad.height() * 0.5))
            mm.mouseMoveEvent(
                _mouse_event(
                    QEvent.Type.MouseMove,
                    QPointF(grab_pt.x() + 18.0, grab_pt.y() + 12.0),
                    Qt.MouseButton.LeftButton,
                )
            )
            center_after = pad.widget_to_logical(QPointF(pad.width() * 0.5, pad.height() * 0.5))
            self.assertGreater(center_after.x(), center_before.x())
            self.assertGreater(center_after.y(), center_before.y())

            # 3) Arraste contínuo multi-passo (30 eventos puxando muito além das bordas do minimapa)
            for i in range(1, 31):
                mm.mouseMoveEvent(
                    _mouse_event(
                        QEvent.Type.MouseMove,
                        QPointF(grab_pt.x() + i * 25.0, grab_pt.y() + i * 20.0),
                        Qt.MouseButton.LeftButton,
                    )
                )
            mm.mouseReleaseEvent(
                _mouse_event(
                    QEvent.Type.MouseButtonRelease,
                    QPointF(grab_pt.x() + 750.0, grab_pt.y() + 600.0),
                    Qt.MouseButton.NoButton,
                )
            )

            ox, oy = pad.offset
            self.assertTrue(math.isfinite(ox) and math.isfinite(oy))
            # Estritamente limitado (sem disparo exponencial para milhões de pixels)
            self.assertLess(abs(ox), 4000.0)
            self.assertLess(abs(oy), 4000.0)

            # Escala do minimapa permanece estável (sem realimentação do viewport no world_rect)
            _sheet1, _vp1, _w1, scale_after, _ox1, _oy1 = mm._compute_mapping()
            self.assertAlmostEqual(scale_before, scale_after, places=5)
            self.assertFalse(mm.grab().isNull())

            # 4) Pan extremo por pan_by() também respeita clamp e reset_view()/fit_to_strokes() restauram
            pad.pan_by(1_000_000.0, -1_000_000.0)
            self.assertLess(abs(pad.offset[0]), 4000.0)
            self.assertLess(abs(pad.offset[1]), 4000.0)

            self.assertTrue(pad.fit_to_strokes())
            self.assertTrue(math.isfinite(pad.offset[0]) and math.isfinite(pad.offset[1]))
            pad.reset_view()
            self.assertEqual(pad.offset, (0.0, 0.0))
            self.assertAlmostEqual(pad.zoom, 1.0, places=5)

            # 5) Clique na área dos botões +/- à direita não inicia drag nem distorce offset
            mm.mousePressEvent(
                _mouse_event(
                    QEvent.Type.MouseButtonPress,
                    QPointF(mm.width() - 12.0, 18.0),
                    Qt.MouseButton.LeftButton,
                )
            )
            self.assertFalse(mm._dragging)
            mm.zoom_in_btn.click()
            self.assertFalse(mm._dragging)
            self.assertGreater(pad.zoom, 1.0)
            mm.zoom_out_btn.click()
            self.assertAlmostEqual(pad.zoom, 1.0, places=5)
        finally:
            pad.close()
            pad.deleteLater()

    def test_back_area_short_and_medium_answers_no_spurious_scrollbar(self) -> None:
        import dataclasses
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget
        from mdnotes.theme import LIGHT, PALETTES

        short_raw = "Resposta curta: O(n log n) no caso médio.\n\n  "
        medium_raw = " ".join(
            f"Passo {i}: descrever a invariante do laço e a complexidade de tempo e espaço do algoritmo."
            for i in range(1, 8)
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.apply_theme(PALETTES[LIGHT])
            try:
                deck = widget.store.create_deck("Algoritmos")
                c_short = widget.store.create_card(deck.id, front="Complexidade", back=short_raw)
                c_med = widget.store.create_card(deck.id, front="Explicação", back=medium_raw)
                widget.start_study(deck.id)

                for rw, rh in ((1440, 900), (1280, 720)):
                    widget.resize(rw, rh)
                    widget.show()
                    for _ in range(3):
                        QApplication.processEvents()

                    for expanded in (False, True):
                        saved_back = widget.store.get_card(c_short.id).back
                        # 1) Resposta curta (inclui teste com newlines finais no objeto em memória)
                        c_short_trailing = dataclasses.replace(c_short, back=short_raw)
                        widget._current_card = c_short_trailing
                        widget._answer_revealed = False
                        widget._render_study_card()
                        widget.set_scratchpad_expanded(expanded)
                        widget.reveal_answer()
                        for _ in range(4):
                            QApplication.processEvents()

                        vbar = widget.back_scroll_area.verticalScrollBar()
                        vp_w = max(1, widget.back_scroll_area.viewport().width() - 4)
                        lbl_h = widget.back_label.heightForWidth(vp_w)
                        self.assertTrue(widget.back_section.isVisible())
                        self.assertTrue(widget.back_label.isVisible())
                        self.assertEqual(widget.back_label.text(), short_raw.rstrip("\r\n "))
                        self.assertEqual(c_short_trailing.back, short_raw)
                        self.assertEqual(widget.store.get_card(c_short.id).back, saved_back)
                        self.assertEqual(vbar.maximum(), 0)
                        self.assertFalse(vbar.isVisible())
                        self.assertGreaterEqual(widget.back_scroll_area.viewport().height(), lbl_h)

                        # 2) Resposta média (4–7 linhas quebradas): cresce sem scrollbar nem sobreposição
                        widget._current_card = c_med
                        widget._answer_revealed = False
                        widget._render_study_card()
                        widget.set_scratchpad_expanded(expanded)
                        widget.reveal_answer()
                        for _ in range(4):
                            QApplication.processEvents()

                        vbar = widget.back_scroll_area.verticalScrollBar()
                        vp_w = max(1, widget.back_scroll_area.viewport().width() - 4)
                        lbl_h = widget.back_label.heightForWidth(vp_w)
                        self.assertEqual(vbar.maximum(), 0)
                        self.assertFalse(vbar.isVisible())
                        self.assertGreaterEqual(widget.back_scroll_area.viewport().height(), lbl_h)
                        self.assertGreaterEqual(
                            widget.scratchpad_container.geometry().top(),
                            widget.back_section.geometry().bottom(),
                        )
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_back_area_very_long_answer_caps_height_and_scrolls_from_top(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget
        from mdnotes.theme import DARK, PALETTES

        long_raw = "\n".join(
            f"Linha {i}: resolução extensa passo a passo com demonstração formal completa."
            for i in range(1, 35)
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.apply_theme(PALETTES[DARK])
            try:
                deck = widget.store.create_deck("Cálculo")
                widget.store.create_card(deck.id, front="Demonstre o teorema", back=long_raw)
                widget.start_study(deck.id)

                for rw, rh in ((1440, 900), (1280, 720)):
                    widget.resize(rw, rh)
                    widget.show()
                    for _ in range(3):
                        QApplication.processEvents()

                    for expanded in (False, True):
                        widget._answer_revealed = False
                        widget._render_study_card()
                        widget.set_scratchpad_expanded(expanded)
                        widget.reveal_answer()
                        for _ in range(4):
                            QApplication.processEvents()

                        vbar = widget.back_scroll_area.verticalScrollBar()
                        card_vp_h = widget._study_card_scroll.viewport().height()
                        self.assertGreater(vbar.maximum(), 0)
                        self.assertEqual(vbar.value(), 0)
                        self.assertLessEqual(
                            widget.back_scroll_area.height(),
                            max(165, int(card_vp_h * 0.45)),
                        )
                        self.assertGreaterEqual(widget.scratchpad_container.height(), 180)
                        self.assertEqual(widget.action_stack.currentIndex(), 1)
                        self.assertTrue(widget.action_stack.isVisible())
                        for btn in widget.rate_buttons.values():
                            self.assertTrue(btn.isVisible())
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()

    def test_back_area_dynamic_transitions_and_sketch_toggle(self) -> None:
        import tempfile
        from pathlib import Path

        from mdnotes.flashcards.widget import FlashcardsWidget
        from mdnotes.theme import LIGHT, PALETTES

        long_raw = "\n".join(f"Resolução linha {i}" for i in range(1, 32))
        short_raw = "42"
        medium_raw = " ".join(
            f"Detalhe intermediário número {i} que quebra em múltiplas linhas no card."
            for i in range(1, 8)
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            widget = FlashcardsWidget(workspace=ws)
            widget.apply_theme(PALETTES[LIGHT])
            widget.resize(1440, 900)
            widget.show()
            try:
                deck = widget.store.create_deck("Transições")
                c_long = widget.store.create_card(deck.id, front="Longa", back=long_raw)
                c_short = widget.store.create_card(deck.id, front="Curta", back=short_raw)
                c_med = widget.store.create_card(deck.id, front="Média", back=medium_raw)
                widget.start_study(deck.id)

                # Longa: rola até a metade
                widget._current_card = c_long
                widget._answer_revealed = False
                widget._render_study_card()
                widget.reveal_answer()
                for _ in range(4):
                    QApplication.processEvents()
                vbar = widget.back_scroll_area.verticalScrollBar()
                self.assertGreater(vbar.maximum(), 0)
                vbar.setValue(vbar.maximum() // 2)
                long_h = widget.back_scroll_area.height()

                # Longa -> Curta: altura encolhe, scrollbar some e posição volta para 0
                widget._current_card = c_short
                widget._answer_revealed = False
                widget._render_study_card()
                widget.reveal_answer()
                for _ in range(4):
                    QApplication.processEvents()
                short_h = widget.back_scroll_area.height()
                self.assertLess(short_h, long_h)
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().maximum(), 0)
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().value(), 0)

                # Curta -> Média: cresce de volta sem scrollbar
                widget._current_card = c_med
                widget._answer_revealed = False
                widget._render_study_card()
                widget.reveal_answer()
                for _ in range(4):
                    QApplication.processEvents()
                med_h = widget.back_scroll_area.height()
                self.assertGreater(med_h, short_h)
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().maximum(), 0)

                # Alternar Sketch off -> on e entrar/sair do modo expandido recalcula sem quebrar
                widget.set_scratchpad_enabled(False)
                for _ in range(4):
                    QApplication.processEvents()
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().maximum(), 0)

                widget.set_scratchpad_enabled(True)
                widget.set_scratchpad_expanded(True)
                for _ in range(4):
                    QApplication.processEvents()
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().maximum(), 0)
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().value(), 0)

                widget.set_scratchpad_expanded(False)
                widget.resize(1280, 720)
                for _ in range(4):
                    QApplication.processEvents()
                self.assertEqual(widget.back_scroll_area.verticalScrollBar().maximum(), 0)
                self.assertGreaterEqual(
                    widget.back_scroll_area.viewport().height(),
                    widget.back_label.heightForWidth(
                        max(1, widget.back_scroll_area.viewport().width() - 4)
                    ),
                )
            finally:
                widget.cleanup()
                widget.close()
                widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
