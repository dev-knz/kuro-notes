"""Testes do dock lateral flutuante de presets de caneta e agrupamento da toolbar do canvas."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, QSize
from PySide6.QtWidgets import QApplication, QFrame

from mdnotes import icons, storage, theme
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
from mdnotes.drawing.preset_dock import _preset_slot_icon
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
            self.assertFalse(view.is_pen_preset_dock_visible)
            self.assertTrue(dock.isHidden())
            self.assertEqual(view.canvas.left_dock_padding, 0.0)
            view.set_pen_preset_dock_visible(True)
            self._app.processEvents()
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
            self.assertFalse(view.pen_btn.isChecked())

            # Clicar no botão Caneta da toolbar sai do marca-texto imediatamente
            view.pen_btn.click()
            self.assertEqual(view.canvas.tool, TOOL_PEN)
            self.assertFalse(view.canvas.is_highlighter)
            self.assertTrue(view.pen_btn.isChecked())
            self.assertFalse(view.width_btns["highlighter"].isChecked())

            # Voltar ao marca-texto pelo dock e sair para outro slot de caneta do dock
            dock.slot_buttons[4].click()
            self.assertTrue(view.canvas.is_highlighter)
            dock.slot_buttons[0].click()
            self.assertEqual(view.canvas.tool, TOOL_PEN)
            self.assertFalse(view.canvas.is_highlighter)
            self.assertTrue(view.pen_btn.isChecked())
            self.assertFalse(view.width_btns["highlighter"].isChecked())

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

            # Seleciona slot 2, customiza cor/espessura e salva via sinal do menu de contexto do dock
            view.pen_preset_dock.slot_buttons[2].click()
            view.canvas.set_color("#0ea5e9")
            view.canvas.set_pen(3.6, False)
            view.pen_preset_dock.savePresetRequested.emit(2)

            self.assertEqual(view.pen_presets[2].color, "#0ea5e9")
            self.assertAlmostEqual(view.pen_presets[2].width, 3.6, places=2)
            self.assertTrue(bool(settings.value(PEN_PRESETS_SETTINGS_KEY, "", str)))

            # Recolher dock pela lingueta discreta persiste em QSettings e remove padding esquerdo
            view.set_pen_preset_dock_visible(True)
            self.assertEqual(view.canvas.left_dock_padding, 64.0)
            view.pen_preset_dock.collapse_btn.click()
            self.assertTrue(view.pen_preset_dock.is_collapsed)
            self.assertEqual(view.pen_preset_dock.width(), 18)
            self.assertEqual(view.canvas.left_dock_padding, 0.0)
            self.assertTrue(bool(settings.value(PEN_DOCK_COLLAPSED_KEY, False, bool)))

            view.close()
            view.deleteLater()

            # Nova instância restaura slot customizado e estado recolhido
            settings2 = QSettings(settings_file, QSettings.Format.IniFormat)
            view2 = DrawingView(autosave_ms=50, settings=settings2)
            view2.resize(1000, 720)
            view2.apply_theme(theme.palette(theme.DARK))
            view2.set_pen_preset_dock_visible(True)
            self.assertEqual(view2.pen_presets[2].color, "#0ea5e9")
            self.assertAlmostEqual(view2.pen_presets[2].width, 3.6, places=2)
            self.assertTrue(view2.pen_preset_dock.is_collapsed)
            self.assertEqual(view2.canvas.left_dock_padding, 0.0)

            # Expande com 1 clique na aba e aplica o slot restaurado
            view2.pen_preset_dock.collapse_btn.click()
            self.assertFalse(view2.pen_preset_dock.is_collapsed)
            self.assertEqual(view2.pen_preset_dock.width(), 44)
            self.assertEqual(view2.canvas.left_dock_padding, 64.0)
            view2.pen_preset_dock.slot_buttons[2].click()
            self.assertEqual(view2.canvas.color, "#0ea5e9")
            self.assertAlmostEqual(view2.canvas.pen_width, 3.6, places=2)

            # Reset do slot via sinal do menu de contexto restaura o padrão
            view2.pen_preset_dock.resetPresetRequested.emit(2)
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
            view.set_pen_preset_dock_visible(True)
            self._app.processEvents()
            view.canvas.reset_view(scroll_to_top=True)
            self._app.processEvents()

            # Toolbar superior fixa full-width de 48px com 5 swatches rápidos + HSV + 3 grupos internos
            tb = view._toolbar
            self.assertEqual(tb.x(), 0)
            self.assertEqual(tb.y(), 0)
            self.assertEqual(tb.width(), view.width())
            self.assertEqual(tb.height(), 48)
            self.assertFalse(hasattr(view, "color_picker_btn"))
            self.assertFalse(hasattr(view, "color_slot_buttons"))
            self.assertTrue(view.context_tool_dock.custom_color_btn.isVisible())
            self.assertGreaterEqual(view.canvas.y(), tb.y() + tb.height())
            self.assertGreaterEqual(view.pen_preset_dock.y(), tb.y() + tb.height())
            self.assertEqual(view.pen_preset_dock.width(), 44)
            self.assertFalse(hasattr(view.pen_preset_dock, "save_slot_btn"))
            self.assertTrue(hasattr(view.pen_preset_dock, "collapse_btn"))

            # Com dock expandido e padding esquerdo de 64px, dock não sobrepõe a margem esquerda da página
            self.assertEqual(view.canvas.left_dock_padding, 64.0)
            dock_right_in_canvas = view.pen_preset_dock.x() + view.pen_preset_dock.width() - view.canvas.x()
            page_left_in_canvas = view.canvas.mapFromScene(0.0, 0.0).x()
            self.assertGreater(page_left_in_canvas, dock_right_in_canvas)

            # Ao recolher, aba fina encosta na borda esquerda e remove o padding extra
            view.pen_preset_dock.collapse_btn.click()
            self._app.processEvents()
            self.assertEqual(view.pen_preset_dock.x(), view.canvas.x())
            self.assertEqual(view.pen_preset_dock.width(), 18)
            self.assertEqual(view.canvas.left_dock_padding, 0.0)
            view.pen_preset_dock.collapse_btn.click()
            self._app.processEvents()
            self.assertEqual(view.canvas.left_dock_padding, 64.0)

            view.pdf_nav_drawer.show()
            self._app.processEvents()
            self.assertGreaterEqual(view.pdf_nav_drawer.y(), tb.y() + tb.height())
            view.pdf_nav_drawer.hide()
            self._app.processEvents()

            groups = tb.findChildren(QFrame, "DrawToolbarGroup")
            self.assertEqual(len(groups), 4)
            light_qss = theme.stylesheet(theme.palette(theme.LIGHT))
            self.assertIn("QFrame#PenPresetDock", light_qss)
            self.assertIn("background: #FAF9F6;", light_qss)
            self.assertIn("border: 1px solid #DCD9D0;", light_qss)
            self.assertIn("rgba(43, 91, 132, 0.11)", light_qss)
            self.assertNotIn("background: #1E222B;", light_qss)

            dark_qss = theme.stylesheet(theme.palette(theme.DARK))
            self.assertIn("QFrame#PenPresetDock", dark_qss)
            self.assertIn("background: #1E222B;", dark_qss)
            self.assertIn("border: 1px solid #2E3340;", dark_qss)

            for qss in (light_qss, dark_qss):
                self.assertIn("QFrame#DrawToolbarGroup", qss)
                self.assertIn("QToolButton#DrawColorSwatchBtn:checked", qss)
                self.assertIn("QToolButton#DrawSizeBtn:checked", qss)

            # Em modo read_only, o dock oculta automaticamente, zera padding esquerdo e ignora cliques
            self.assertFalse(view.pen_preset_dock.isHidden())
            view.set_read_only(True)
            self.assertTrue(view.pen_preset_dock.isHidden())
            self.assertEqual(view.canvas.left_dock_padding, 0.0)
            prev_color = view.canvas.color
            view.apply_pen_preset(4)
            self.assertEqual(view.canvas.color, prev_color)

            # Ao sair de read_only, o dock e o padding esquerdo voltam
            view.set_read_only(False)
            self.assertFalse(view.pen_preset_dock.isHidden())
            self.assertEqual(view.canvas.left_dock_padding, 64.0)

            view.close()
            view.deleteLater()

    @staticmethod
    def _has_visible_pixels(icon_obj, logical_size: int) -> bool:
        img = icon_obj.pixmap(QSize(logical_size, logical_size)).toImage()
        if img.isNull():
            return False
        for y in range(img.height()):
            for x in range(img.width()):
                if img.pixelColor(x, y).alpha() > 0:
                    return True
        return False

    def test_highlighter_vector_icon_renders_in_light_and_dark_themes(self) -> None:
        light_pal = theme.palette(theme.LIGHT)
        dark_pal = theme.palette(theme.DARK)

        light_icon = icons.icon("highlighter", light_pal.text_strong)
        dark_icon = icons.icon("highlighter", dark_pal.text_strong)
        self.assertFalse(light_icon.isNull())
        self.assertFalse(dark_icon.isNull())
        self.assertTrue(self._has_visible_pixels(light_icon, 16))
        self.assertTrue(self._has_visible_pixels(dark_icon, 16))

        light_img = light_icon.pixmap(QSize(16, 16)).toImage()
        dark_img = dark_icon.pixmap(QSize(16, 16)).toImage()
        self.assertNotEqual(light_img, dark_img)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)
            view = DrawingView(autosave_ms=50, settings=settings)
            hl_btn = view.width_btns["highlighter"]

            for theme_name in (theme.LIGHT, theme.DARK):
                view.apply_theme(theme.palette(theme_name))
                self.assertFalse(hl_btn.icon().isNull())
                self.assertTrue(self._has_visible_pixels(hl_btn.icon(), 15))
                self.assertEqual(hl_btn.size(), view.eraser_btn.size())
                self.assertEqual(hl_btn.iconSize(), view.eraser_btn.iconSize())

            view.close()
            view.deleteLater()

    def test_preset_dock_nib_icons_render_distinctly_across_themes_and_widths(self) -> None:
        thin_pen = PenPreset(tool=PEN_PRESET_TOOL_PEN, color="#2563eb", dark_color="#60a5fa", width=1.2)
        thick_pen = PenPreset(tool=PEN_PRESET_TOOL_PEN, color="#2563eb", dark_color="#60a5fa", width=5.4)
        thin_hl = PenPreset(tool=PEN_PRESET_TOOL_HIGHLIGHTER, color="#facc15", width=8.0)
        wide_hl = PenPreset(tool=PEN_PRESET_TOOL_HIGHLIGHTER, color="#facc15", width=32.0)

        for theme_name in (theme.LIGHT, theme.DARK):
            pal = theme.palette(theme_name)
            dark_theme = theme_name == theme.DARK
            for dark_surface in (False, True):
                ic_thin_pen = _preset_slot_icon(
                    thin_pen,
                    dark_surface=dark_surface,
                    border_hex=pal.border,
                    dark_theme=dark_theme,
                )
                ic_thick_pen = _preset_slot_icon(
                    thick_pen,
                    dark_surface=dark_surface,
                    border_hex=pal.border,
                    dark_theme=dark_theme,
                )
                ic_thin_hl = _preset_slot_icon(
                    thin_hl,
                    dark_surface=dark_surface,
                    border_hex=pal.border,
                    dark_theme=dark_theme,
                )
                ic_wide_hl = _preset_slot_icon(
                    wide_hl,
                    dark_surface=dark_surface,
                    border_hex=pal.border,
                    dark_theme=dark_theme,
                )

                for ic in (ic_thin_pen, ic_thick_pen, ic_thin_hl, ic_wide_hl):
                    self.assertFalse(ic.isNull())
                    pm = ic.pixmap(QSize(28, 28), 2.0)
                    self.assertGreaterEqual(pm.devicePixelRatio(), 2.0)
                    self.assertTrue(self._has_visible_pixels(ic, 28))

                self.assertNotEqual(
                    ic_thin_pen.pixmap(QSize(28, 28)).toImage(),
                    ic_thick_pen.pixmap(QSize(28, 28)).toImage(),
                )
                self.assertNotEqual(
                    ic_thin_hl.pixmap(QSize(28, 28)).toImage(),
                    ic_wide_hl.pixmap(QSize(28, 28)).toImage(),
                )
                self.assertNotEqual(
                    ic_thin_pen.pixmap(QSize(28, 28)).toImage(),
                    ic_thin_hl.pixmap(QSize(28, 28)).toImage(),
                )

        # Dock renderiza todos os 5 slots em pílula enxuta de 44px e atualiza ícones ao alternar tema
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)
            view = DrawingView(autosave_ms=50, settings=settings)
            dock = view.pen_preset_dock

            view.apply_theme(theme.palette(theme.LIGHT))
            self.assertEqual(dock.width(), 44)
            light_slot_imgs = [btn.icon().pixmap(QSize(28, 28)).toImage() for btn in dock.slot_buttons]
            light_chevron_img = dock.collapse_btn.icon().pixmap(QSize(10, 10)).toImage()
            for btn in dock.slot_buttons:
                self.assertFalse(btn.icon().isNull())
                self.assertEqual(btn.iconSize(), QSize(28, 28))
                self.assertTrue(self._has_visible_pixels(btn.icon(), 28))

            view.apply_theme(theme.palette(theme.DARK))
            self.assertEqual(dock.width(), 44)
            dark_slot_imgs = [btn.icon().pixmap(QSize(28, 28)).toImage() for btn in dock.slot_buttons]
            dark_chevron_img = dock.collapse_btn.icon().pixmap(QSize(10, 10)).toImage()
            for idx, btn in enumerate(dock.slot_buttons):
                self.assertFalse(btn.icon().isNull())
                self.assertTrue(self._has_visible_pixels(btn.icon(), 28))
                self.assertNotEqual(light_slot_imgs[idx], dark_slot_imgs[idx])
            self.assertNotEqual(light_chevron_img, dark_chevron_img)

            # Verifica também o chevron da lingueta recolhida ao alternar de volta para o tema claro
            dock.set_collapsed(True, emit=False)
            dark_collapsed_chevron = dock.collapse_btn.icon().pixmap(QSize(12, 12)).toImage()
            view.apply_theme(theme.palette(theme.LIGHT))
            light_collapsed_chevron = dock.collapse_btn.icon().pixmap(QSize(12, 12)).toImage()
            self.assertNotEqual(dark_collapsed_chevron, light_collapsed_chevron)

            view.close()
            view.deleteLater()

    def test_expand_collapse_repeated_geometry_narrow_split_view_and_scroll_stability(self) -> None:
        from mdnotes.drawing.preset_dock import (
            PEN_DOCK_COLLAPSED_HEIGHT,
            PEN_DOCK_COLLAPSED_WIDTH,
            PEN_DOCK_EXPANDED_HEIGHT,
            PEN_DOCK_WIDTH,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)
            drawing_path = storage.create_drawing(root, "SplitGeometry")

            view = DrawingView(autosave_ms=50, settings=settings)
            view.resize(960, 700)
            view.apply_theme(theme.palette(theme.LIGHT))
            view.load_file(drawing_path)
            view.show()
            view.set_pen_preset_dock_visible(True)
            self._app.processEvents()

            dock = view.pen_preset_dock
            tb = view._toolbar
            self.assertIs(dock.parent(), view)

            # Simula scroll e zoom do usuário e testa múltiplos ciclos expandir/recolher em largura normal e estreita (Split View)
            for vw, vh in ((960, 700), (460, 520)):
                view.resize(vw, vh)
                self._app.processEvents()
                vbar = view.canvas.verticalScrollBar()
                if vbar is not None and vbar.maximum() > 40:
                    vbar.setValue(40)
                scroll_before = vbar.value() if vbar is not None else 0
                zoom_before = float(view.canvas.scale_factor)
                toolbar_bottom = tb.y() + tb.height()

                for _ in range(3):
                    # Estado expandido
                    if dock.is_collapsed:
                        dock.collapse_btn.click()
                        self._app.processEvents()
                    self.assertTrue(dock.isVisible())
                    self.assertEqual(dock.width(), PEN_DOCK_WIDTH)
                    self.assertEqual(dock.height(), PEN_DOCK_EXPANDED_HEIGHT)
                    self.assertEqual(dock.x(), view.canvas.x() + 8)
                    self.assertGreaterEqual(dock.y(), toolbar_bottom + 8)
                    self.assertLessEqual(dock.y() + dock.height(), view.height())

                    # Alterna para recolhido
                    dock.collapse_btn.click()
                    self._app.processEvents()
                    self.assertTrue(dock.isVisible())
                    self.assertEqual(dock.width(), PEN_DOCK_COLLAPSED_WIDTH)
                    self.assertEqual(dock.height(), PEN_DOCK_COLLAPSED_HEIGHT)
                    self.assertEqual(dock.x(), view.canvas.x())
                    self.assertGreaterEqual(dock.y(), toolbar_bottom + 8)
                    self.assertLessEqual(dock.y() + dock.height(), view.height())

                    # Alterna de volta para expandido
                    dock.collapse_btn.click()
                    self._app.processEvents()
                    self.assertTrue(dock.isVisible())
                    self.assertEqual(dock.width(), PEN_DOCK_WIDTH)
                    self.assertEqual(dock.height(), PEN_DOCK_EXPANDED_HEIGHT)
                    self.assertEqual(dock.x(), view.canvas.x() + 8)
                    self.assertGreaterEqual(dock.y(), toolbar_bottom + 8)
                    self.assertLessEqual(dock.y() + dock.height(), view.height())

                if vbar is not None:
                    self.assertEqual(vbar.value(), scroll_before)
                self.assertAlmostEqual(view.canvas.scale_factor, zoom_before, places=4)

            view.close()
            view.deleteLater()


if __name__ == "__main__":
    unittest.main()
