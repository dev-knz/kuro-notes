"""Testes do dock lateral flutuante de presets de caneta e agrupamento da toolbar do canvas."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFrame

from mdnotes import storage, theme
from mdnotes.drawing import (
    DEFAULT_PEN_PRESETS,
    PEN_DOCK_COLLAPSED_KEY,
    PEN_PRESET_TOOL_HIGHLIGHTER,
    PEN_PRESET_TOOL_PEN,
    PEN_PRESETS_SETTINGS_KEY,
    TOOL_ERASER,
    TOOL_PEN,
    DrawingView,
    PenPreset,
    dumps_pen_presets,
    loads_pen_presets,
)
from mdnotes.drawing_model import PAPER_DARK_DEFAULT


class PenPresetModelTests(unittest.TestCase):
    def test_default_presets_and_serialization_roundtrip(self) -> None:
        self.assertEqual(len(DEFAULT_PEN_PRESETS), 5)
        self.assertEqual(DEFAULT_PEN_PRESETS[0].tool, PEN_PRESET_TOOL_PEN)
        self.assertEqual(DEFAULT_PEN_PRESETS[0].color, "ink")
        self.assertAlmostEqual(DEFAULT_PEN_PRESETS[0].width, 1.8)
        self.assertEqual(DEFAULT_PEN_PRESETS[4].tool, PEN_PRESET_TOOL_HIGHLIGHTER)
        self.assertEqual(DEFAULT_PEN_PRESETS[4].color, "#facc15")
        self.assertAlmostEqual(DEFAULT_PEN_PRESETS[4].width, 14.0)

        custom = list(DEFAULT_PEN_PRESETS)
        custom[2] = PenPreset(tool=PEN_PRESET_TOOL_PEN, color="#9333ea", width=3.2, label="Roxo")
        raw = dumps_pen_presets(custom)
        reloaded = loads_pen_presets(raw)
        self.assertEqual(len(reloaded), 5)
        self.assertEqual(reloaded[2].color, "#9333ea")
        self.assertAlmostEqual(reloaded[2].width, 3.2)
        self.assertEqual(reloaded[2].label, "Roxo")

        # Fallback seguro para JSON inválido ou incompleto
        self.assertEqual(loads_pen_presets("not-json"), list(DEFAULT_PEN_PRESETS))
        partial = loads_pen_presets('[{"tool":"invalid","color":"not-a-color","width":999}]')
        self.assertEqual(len(partial), 5)
        self.assertEqual(partial[0].tool, PEN_PRESET_TOOL_PEN)
        self.assertEqual(partial[0].color, "ink")


class PenPresetDockAndToolbarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_clicking_presets_applies_tool_color_width_and_syncs_toolbar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)
            drawing_path = storage.create_drawing(root, "Estudo")

            view = DrawingView(autosave_ms=50, settings=settings)
            view.resize(1000, 720)
            view.apply_theme(theme.palette(theme.LIGHT))
            view.load_file(drawing_path)
            view.show()
            self._app.processEvents()

            dock = view.pen_preset_dock
            self.assertFalse(dock.isHidden())
            self.assertEqual(len(dock.slot_buttons), 5)

            # Slot 0: caneta fina adaptativa (1.8px)
            dock.slot_buttons[0].click()
            self.assertEqual(view.canvas.tool, TOOL_PEN)
            self.assertFalse(view.canvas.is_highlighter)
            self.assertEqual(view.canvas.color, "ink")
            self.assertAlmostEqual(view.canvas.pen_width, 1.8, places=2)
            self.assertEqual(dock.active_index, 0)
            self.assertTrue(dock.slot_buttons[0].isChecked())
            self.assertTrue(view.pen_btn.isChecked())

            # Slot 1: caneta azul média (#2563eb no papel claro/creme, 2.4px)
            dock.slot_buttons[1].click()
            self.assertEqual(view.canvas.tool, TOOL_PEN)
            self.assertFalse(view.canvas.is_highlighter)
            self.assertEqual(view.canvas.color, "#2563eb")
            self.assertAlmostEqual(view.canvas.pen_width, 2.4, places=2)
            self.assertEqual(dock.active_index, 1)

            # Slot 4: marca-texto amarelo (#facc15, 14px, modo highlighter)
            dock.slot_buttons[4].click()
            self.assertEqual(view.canvas.tool, TOOL_PEN)
            self.assertTrue(view.canvas.is_highlighter)
            self.assertEqual(view.canvas.color, "#facc15")
            self.assertAlmostEqual(view.canvas.pen_width, 14.0, places=2)
            self.assertEqual(dock.active_index, 4)
            self.assertTrue(view.width_btns["highlighter"].isChecked())

            # Trocar para borracha desmarca o slot ativo no dock
            view.set_tool(TOOL_ERASER)
            self.assertIsNone(dock.active_index)
            self.assertFalse(any(btn.isChecked() for btn in dock.slot_buttons))

            # No papel escuro, slot azul usa a variante clara (#60a5fa)
            view.set_paper_color(PAPER_DARK_DEFAULT, persist=False)
            dock.slot_buttons[1].click()
            self.assertEqual(view.canvas.color, "#60a5fa")

            view.close()
            view.deleteLater()

    def test_save_custom_preset_persists_in_qsettings_and_supports_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = str(root / "prefs.ini")
            settings = QSettings(settings_file, QSettings.Format.IniFormat)
            drawing_path = storage.create_drawing(root, "Persistencia")

            view = DrawingView(autosave_ms=50, settings=settings)
            view.resize(1000, 720)
            view.apply_theme(theme.palette(theme.DARK))
            view.load_file(drawing_path)

            # Seleciona slot 2, customiza cor/espessura e salva via botão do dock
            view.pen_preset_dock.slot_buttons[2].click()
            view.canvas.set_color("#0ea5e9")
            view.canvas.set_pen(3.6, False)
            view.pen_preset_dock.save_slot_btn.click()

            self.assertEqual(view.pen_presets[2].color, "#0ea5e9")
            self.assertAlmostEqual(view.pen_presets[2].width, 3.6, places=2)
            self.assertTrue(bool(settings.value(PEN_PRESETS_SETTINGS_KEY, "", str)))

            # Recolher dock também persiste em QSettings
            view.pen_preset_dock.collapse_btn.click()
            self.assertTrue(view.pen_preset_dock.is_collapsed)
            self.assertTrue(bool(settings.value(PEN_DOCK_COLLAPSED_KEY, False, bool)))

            view.close()
            view.deleteLater()

            # Nova instância restaura slot customizado e estado recolhido
            settings2 = QSettings(settings_file, QSettings.Format.IniFormat)
            view2 = DrawingView(autosave_ms=50, settings=settings2)
            view2.resize(1000, 720)
            view2.apply_theme(theme.palette(theme.DARK))
            self.assertEqual(view2.pen_presets[2].color, "#0ea5e9")
            self.assertAlmostEqual(view2.pen_presets[2].width, 3.6, places=2)
            self.assertTrue(view2.pen_preset_dock.is_collapsed)

            # Expande e aplica o slot restaurado
            view2.pen_preset_dock.collapse_btn.click()
            self.assertFalse(view2.pen_preset_dock.is_collapsed)
            view2.pen_preset_dock.slot_buttons[2].click()
            self.assertEqual(view2.canvas.color, "#0ea5e9")
            self.assertAlmostEqual(view2.canvas.pen_width, 3.6, places=2)

            # Reset do slot restaura o padrão
            view2.reset_preset_slot(2)
            self.assertEqual(view2.pen_presets[2], DEFAULT_PEN_PRESETS[2])

            view2.close()
            view2.deleteLater()

    def test_dock_hides_automatically_in_read_only_mode_and_toolbar_groups_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)
            drawing_path = storage.create_drawing(root, "Leitura")

            view = DrawingView(autosave_ms=50, settings=settings)
            view.resize(1000, 720)
            view.apply_theme(theme.palette(theme.DARK))
            view.load_file(drawing_path)
            view.show()
            self._app.processEvents()

            # Toolbar superior organizada em 3 grupos visuais (DrawToolbarGroup)
            groups = view._toolbar.findChildren(QFrame, "DrawToolbarGroup")
            self.assertEqual(len(groups), 3)
            for theme_name in (theme.LIGHT, theme.DARK):
                qss = theme.stylesheet(theme.palette(theme_name))
                self.assertIn("QFrame#PenPresetDock", qss)
                self.assertIn("QFrame#DrawToolbarGroup", qss)

            # Em modo read_only, o dock oculta automaticamente e ignora cliques de preset
            self.assertFalse(view.pen_preset_dock.isHidden())
            view.set_read_only(True)
            self.assertTrue(view.pen_preset_dock.isHidden())
            prev_color = view.canvas.color
            view.apply_pen_preset(4)
            self.assertEqual(view.canvas.color, prev_color)

            # Ao sair de read_only, o dock volta a aparecer
            view.set_read_only(False)
            self.assertFalse(view.pen_preset_dock.isHidden())

            view.close()
            view.deleteLater()


if __name__ == "__main__":
    unittest.main()
