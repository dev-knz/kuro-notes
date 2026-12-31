"""Testes de estilos de cursor da caneta, persistência no QSettings e diálogo de Configurações."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from mdnotes import theme
from mdnotes.drawing.canvas import (
    DEFAULT_PEN_CURSOR,
    PEN_CURSOR_CROSS,
    PEN_CURSOR_DOT,
    PEN_CURSOR_RING,
    PEN_CURSOR_SETTINGS_KEY,
    TOOL_ERASER,
    TOOL_HAND,
    TOOL_INSERT_SPACE,
    TOOL_LASER,
    TOOL_LASSO,
    TOOL_PEN,
    TOOL_SELECT,
    DrawingCanvas,
    build_pen_cursor,
)
from mdnotes.drawing.view import DEFAULT_PAPER_COLOR_KEY, MINIMAP_VISIBLE_KEY, DrawingView
from mdnotes.drawing_model import (
    PAPER_CREAM_GOODNOTES,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    resolve_color,
)
from mdnotes.settings_dialog import (
    SETTINGS_TAB_GENERAL,
    SETTINGS_TAB_SHORTCUTS,
    SettingsDialog,
)
from mdnotes.sidebar import Sidebar


class PenCursorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_build_pen_cursor_shapes_and_hotspots(self) -> None:
        cross = build_pen_cursor(PEN_CURSOR_CROSS)
        self.assertEqual(cross.shape(), Qt.CursorShape.CrossCursor)

        dot = build_pen_cursor(PEN_CURSOR_DOT, color="#dc2626")
        self.assertEqual(dot.shape(), Qt.CursorShape.BitmapCursor)
        dot_pm = dot.pixmap()
        self.assertFalse(dot_pm.isNull())
        dpr = dot_pm.devicePixelRatio()
        self.assertGreaterEqual(dpr, 2.0)
        logical_w = round(dot_pm.width() / dpr)
        logical_h = round(dot_pm.height() / dpr)
        self.assertEqual(dot.hotSpot().x(), logical_w // 2)
        self.assertEqual(dot.hotSpot().y(), logical_h // 2)
        # Centro preenchido com a cor da caneta e sem anel externo afastado
        dot_img = dot_pm.toImage()
        center_px = dot_img.pixelColor(dot_pm.width() // 2, dot_pm.height() // 2)
        self.assertEqual(center_px.name(), "#dc2626")
        self.assertEqual(dot_img.pixelColor(1, 1).alpha(), 0)

        # Ponto da borracha usa #18181b preenchido no centro
        eraser_dot = build_pen_cursor(PEN_CURSOR_DOT)
        eraser_pm = eraser_dot.pixmap()
        eraser_center = eraser_pm.toImage().pixelColor(eraser_pm.width() // 2, eraser_pm.height() // 2)
        self.assertEqual(eraser_center.name(), "#18181b")

        tiny_ring = build_pen_cursor(PEN_CURSOR_RING, diameter=4.0)
        small_ring = build_pen_cursor(PEN_CURSOR_RING, diameter=12.0)
        large_ring = build_pen_cursor(PEN_CURSOR_RING, diameter=36.0)
        self.assertEqual(small_ring.shape(), Qt.CursorShape.BitmapCursor)
        self.assertEqual(large_ring.shape(), Qt.CursorShape.BitmapCursor)
        tiny_pm = tiny_ring.pixmap()
        small_pm = small_ring.pixmap()
        large_pm = large_ring.pixmap()
        # Diâmetro mínimo de 12 px para o anel vazado
        self.assertEqual(tiny_pm.width(), small_pm.width())
        self.assertGreaterEqual(small_pm.width(), 19)
        self.assertGreater(large_pm.width(), small_pm.width())
        self.assertEqual(large_ring.hotSpot().x(), large_pm.width() // 2)
        self.assertEqual(large_ring.hotSpot().y(), large_pm.height() // 2)
        # Centro do anel deve permanecer vazado (transparente)
        center_color = large_pm.toImage().pixelColor(large_ring.hotSpot())
        self.assertEqual(center_color.alpha(), 0)
        self.assertEqual(small_pm.toImage().pixelColor(small_ring.hotSpot()).alpha(), 0)

    def test_canvas_applies_custom_cursor_only_for_pen_and_eraser(self) -> None:
        canvas = DrawingCanvas()
        canvas.set_pen_cursor_style(PEN_CURSOR_DOT)

        canvas.set_tool(TOOL_PEN)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.BitmapCursor)

        canvas.set_tool(TOOL_ERASER)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.BitmapCursor)

        # Demais ferramentas mantêm seus cursores próprios
        canvas.set_tool(TOOL_HAND)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.OpenHandCursor)

        canvas.set_tool(TOOL_SELECT)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.ArrowCursor)

        canvas.set_tool(TOOL_INSERT_SPACE)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.SizeVerCursor)

        canvas.set_tool(TOOL_LASSO)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.CrossCursor)

        canvas.set_tool(TOOL_LASER)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.CrossCursor)

        # Voltando para caneta em modo cruz
        canvas.set_tool(TOOL_PEN)
        canvas.set_pen_cursor_style(PEN_CURSOR_CROSS)
        self.assertEqual(canvas.viewport().cursor().shape(), Qt.CursorShape.CrossCursor)
        canvas.cleanup()

    def test_ring_cursor_scales_with_pen_width_and_zoom(self) -> None:
        canvas = DrawingCanvas()
        canvas.set_tool(TOOL_PEN)
        canvas.set_pen_cursor_style(PEN_CURSOR_RING)

        canvas.set_pen(4.0, False)
        canvas.set_zoom_scale(1.0)
        w_small = canvas.viewport().cursor().pixmap().width()

        canvas.set_pen(24.0, False)
        w_thick = canvas.viewport().cursor().pixmap().width()
        self.assertGreater(w_thick, w_small)

        canvas.set_zoom_scale(2.0)
        w_zoomed = canvas.viewport().cursor().pixmap().width()
        self.assertGreater(w_zoomed, w_thick)
        canvas.cleanup()

    def test_dot_cursor_automatic_contrast_border(self) -> None:
        # Ponto claro (lightnessF() > 0.65) -> borda externa escura
        light_dot = build_pen_cursor(PEN_CURSOR_DOT, color="#f4f4f5", dpr=2.0)
        light_img = light_dot.pixmap().toImage()
        cx = light_img.width() // 2
        cy = light_img.height() // 2
        self.assertEqual(light_img.pixelColor(cx, cy).name(), "#f4f4f5")
        # Anel de borda (~radius 2.0 logical = 4 px físicos a partir do centro)
        border_light = light_img.pixelColor(cx + 4, cy)
        self.assertGreater(border_light.alpha(), 100)
        self.assertLess(border_light.lightnessF(), 0.35)

        # Ponto escuro (lightnessF() <= 0.65) -> borda externa branca
        dark_dot = build_pen_cursor(PEN_CURSOR_DOT, color="#18181b", dpr=2.0)
        dark_img = dark_dot.pixmap().toImage()
        self.assertEqual(dark_img.pixelColor(cx, cy).name(), "#18181b")
        border_dark = dark_img.pixelColor(cx + 4, cy)
        self.assertGreater(border_dark.alpha(), 100)
        self.assertGreater(border_dark.lightnessF(), 0.65)

    def test_adaptive_color_follows_page_background_in_dark_theme(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.Format.IniFormat)
            view = DrawingView(settings=settings)
            try:
                view.apply_theme(theme.palette(theme.DARK))
                view.set_pen_cursor_style(PEN_CURSOR_DOT)
                view.select_color_slot(0)

                def _toolbar_slot0_hex() -> str:
                    pm = view.context_tool_dock.color_swatch_btns[0].icon().pixmap(22, 22)
                    img = pm.toImage()
                    return img.pixelColor(img.width() // 2, img.height() // 2).name()

                def _dot_cursor_center_hex() -> str:
                    pm = view.canvas.viewport().cursor().pixmap()
                    img = pm.toImage()
                    return img.pixelColor(img.width() // 2, img.height() // 2).name()

                dark_ink = resolve_color("ink", dark=False)
                light_ink = resolve_color("ink", dark=True)

                # Tema escuro + papel seguindo o tema (escuro) -> tinta clara
                view.set_paper_color(None, persist=False)
                self.assertEqual(view.resolve_palette_color("ink"), light_ink)
                self.assertEqual(_toolbar_slot0_hex(), light_ink)
                self.assertEqual(_dot_cursor_center_hex(), light_ink)

                # Tema escuro + folha amarela/creme -> tinta preta/grafite na barra e no cursor dot
                view.set_paper_color(PAPER_CREAM_GOODNOTES, persist=False)
                self.assertEqual(view.resolve_palette_color("ink"), dark_ink)
                self.assertEqual(_toolbar_slot0_hex(), dark_ink)
                self.assertEqual(_dot_cursor_center_hex(), dark_ink)

                # Tema escuro + folha branca -> tinta preta/grafite na barra e no cursor dot
                view.set_paper_color(PAPER_LIGHT_DEFAULT, persist=False)
                self.assertEqual(view.resolve_palette_color("ink"), dark_ink)
                self.assertEqual(_toolbar_slot0_hex(), dark_ink)
                self.assertEqual(_dot_cursor_center_hex(), dark_ink)

                # Tema claro + folha escura -> tinta clara na barra e no cursor dot
                view.apply_theme(theme.palette(theme.LIGHT))
                view.set_paper_color(PAPER_DARK_DEFAULT, persist=False)
                self.assertEqual(view.resolve_palette_color("ink"), light_ink)
                self.assertEqual(_toolbar_slot0_hex(), light_ink)
                self.assertEqual(_dot_cursor_center_hex(), light_ink)
            finally:
                view.close()


class PenCursorPersistenceAndSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_drawing_view_persists_and_restores_pen_cursor_in_qsettings(self) -> None:
        view1 = DrawingView(settings=self.settings)
        self.assertEqual(view1.pen_cursor_style, DEFAULT_PEN_CURSOR)

        view1.set_pen_cursor_style(PEN_CURSOR_DOT)
        self.assertEqual(self.settings.value(PEN_CURSOR_SETTINGS_KEY), PEN_CURSOR_DOT)
        self.assertEqual(view1.canvas.viewport().cursor().shape(), Qt.CursorShape.BitmapCursor)
        view1.close()

        # Nova instância restaura automaticamente o cursor salvo
        view2 = DrawingView(settings=self.settings)
        self.assertEqual(view2.pen_cursor_style, PEN_CURSOR_DOT)
        self.assertEqual(view2.canvas.viewport().cursor().shape(), Qt.CursorShape.BitmapCursor)
        view2.close()

        # Valor inválido no QSettings faz fallback seguro para o padrão
        self.settings.setValue(PEN_CURSOR_SETTINGS_KEY, "invalido")
        view3 = DrawingView(settings=self.settings)
        self.assertEqual(view3.pen_cursor_style, DEFAULT_PEN_CURSOR)
        view3.close()

    def test_settings_dialog_updates_drawing_view_and_emits_theme(self) -> None:
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QKeyEvent, QMouseEvent
        from PySide6.QtWidgets import QWidget

        host = QWidget()
        host.resize(800, 600)
        host.show()

        view = DrawingView(settings=self.settings)
        themes: list[str] = []

        overlay = SettingsDialog(host, theme_name=theme.LIGHT, pen_cursor=view.pen_cursor_style)
        overlay.themeSelected.connect(themes.append)
        overlay.penCursorSelected.connect(view.set_pen_cursor_style)

        # Rótulos curtos e claros
        self.assertEqual(overlay.cursor_buttons[PEN_CURSOR_DOT].text(), "Dot")
        self.assertEqual(overlay.cursor_buttons[PEN_CURSOR_CROSS].text(), "Crosshair")
        self.assertEqual(overlay.cursor_buttons[PEN_CURSOR_RING].text(), "Circle")
        self.assertGreaterEqual(overlay.panel.minimumWidth(), 380)

        overlay.open_settings(theme_name=theme.LIGHT, pen_cursor=view.pen_cursor_style)
        self.app.processEvents()
        self.assertTrue(overlay.is_open)

        overlay.theme_buttons[theme.DARK].click()
        overlay.apply_theme(theme.palette(theme.DARK))
        overlay.cursor_buttons[PEN_CURSOR_RING].click()

        self.assertEqual(themes, [theme.DARK])
        self.assertEqual(view.pen_cursor_style, PEN_CURSOR_RING)
        self.assertEqual(self.settings.value(PEN_CURSOR_SETTINGS_KEY), PEN_CURSOR_RING)
        self.assertEqual(view.canvas.viewport().cursor().shape(), Qt.CursorShape.BitmapCursor)
        for t in (theme.LIGHT, theme.DARK):
            self.assertIn("QFrame#SettingsCard", theme.stylesheet(theme.palette(t)))

        # Clique no backdrop escuro (canto superior esquerdo fora do card) fecha o overlay
        click_outside = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(5.0, 5.0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        overlay.mousePressEvent(click_outside)
        self.assertFalse(overlay.is_open)

        # Esc também fecha o overlay
        overlay.open_settings(theme_name=theme.DARK, pen_cursor=PEN_CURSOR_RING)
        self.assertTrue(overlay.is_open)
        esc_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        overlay.keyPressEvent(esc_ev)
        self.assertFalse(overlay.is_open)

        overlay.cleanup()
        host.close()
        view.close()

    def test_settings_dialog_redesign_controls_preview_and_tabs(self) -> None:
        from PySide6.QtWidgets import QLabel, QWidget

        host = QWidget()
        host.resize(900, 680)
        host.show()

        view = DrawingView(settings=self.settings)
        themes: list[str] = []
        papers: list[str] = []
        minimaps: list[bool] = []

        overlay = SettingsDialog(
            host,
            theme_name=theme.LIGHT,
            pen_cursor=PEN_CURSOR_CROSS,
            default_paper_color=view.default_paper_color,
            minimap_visible=view.minimap_user_visible,
        )
        overlay.themeSelected.connect(themes.append)
        overlay.penCursorSelected.connect(view.set_pen_cursor_style)
        overlay.defaultPaperColorSelected.connect(
            lambda c: (papers.append(c), view.set_default_paper_color_preference(c))
        )
        overlay.minimapVisibilityToggled.connect(
            lambda v: (minimaps.append(v), view.toggle_minimap(v))
        )

        # Modal amplo editorial (alvo 900×560 adaptado à janela) e paleta Light/Dark/Blue no QSS
        self.assertGreaterEqual(overlay.panel.width(), 800)
        self.assertLessEqual(overlay.panel.width(), 900)
        self.assertGreaterEqual(overlay.panel.height(), 500)
        self.assertLessEqual(overlay.panel.height(), 560)
        self.assertEqual(overlay.title_label.text(), "Settings")
        light_qss = theme.stylesheet(theme.palette(theme.LIGHT))
        dark_qss = theme.stylesheet(theme.palette(theme.DARK))
        blue_qss = theme.stylesheet(theme.palette(theme.BLUE))
        self.assertIn("#FBF9F4", light_qss)
        self.assertIn("#F4F1EA", light_qss)
        self.assertIn("#20242D", dark_qss)
        self.assertIn("#1B1E26", dark_qss)
        self.assertIn("#1F3452", blue_qss)
        self.assertIn("#1A2C46", blue_qss)
        self.assertIn("QLabel#ShortcutKbd", light_qss)

        # Hover dos cards de tema usa borda neutra (não confunde com estado selecionado)
        for qss, accent_hex in (
            (light_qss, "#4B637A"),
            (dark_qss, "#7B98BA"),
            (blue_qss, "#7DB8F2"),
        ):
            hover_block = qss.split("QPushButton#SettingsThemeCard:hover {", 1)[1].split("}", 1)[0]
            checked_block = qss.split("QPushButton#SettingsThemeCard:checked,", 1)[1].split("}", 1)[0]
            self.assertNotIn(accent_hex, hover_block)
            self.assertIn(accent_hex, checked_block)

        overlay.open_settings(
            theme_name=theme.LIGHT,
            pen_cursor=PEN_CURSOR_CROSS,
            default_paper_color=PAPER_CREAM_GOODNOTES,
            minimap_visible=True,
        )
        self.app.processEvents()

        # Cards de tema: Claro ativo inicialmente com check único visível
        self.assertTrue(overlay.theme_buttons[theme.LIGHT].isChecked())
        self.assertTrue(overlay.theme_buttons[theme.LIGHT].check_badge.isVisible())
        self.assertFalse(overlay.theme_buttons[theme.DARK].check_badge.isVisible())
        self.assertFalse(overlay.theme_buttons[theme.BLUE].check_badge.isVisible())

        overlay.theme_buttons[theme.DARK].click()
        overlay.apply_theme(theme.palette(theme.DARK))
        self.assertEqual(themes, [theme.DARK])
        self.assertTrue(overlay.theme_buttons[theme.DARK].check_badge.isVisible())
        self.assertFalse(overlay.theme_buttons[theme.LIGHT].check_badge.isVisible())
        self.assertFalse(overlay.theme_buttons[theme.BLUE].check_badge.isVisible())

        # Segmented control do cursor atualiza a prévia ao vivo em tempo real
        for cursor_style in (PEN_CURSOR_DOT, PEN_CURSOR_RING, PEN_CURSOR_CROSS):
            overlay.cursor_buttons[cursor_style].click()
            self.assertEqual(overlay.cursor_preview.cursor_style, cursor_style)
            self.assertEqual(view.pen_cursor_style, cursor_style)

        # Preferências reais de caderno (cor padrão do papel e minimapa)
        overlay.paper_buttons[PAPER_LIGHT_DEFAULT].click()
        self.assertEqual(papers, [PAPER_LIGHT_DEFAULT])
        self.assertEqual(view.default_paper_color, PAPER_LIGHT_DEFAULT)
        self.assertEqual(self.settings.value(DEFAULT_PAPER_COLOR_KEY), PAPER_LIGHT_DEFAULT)

        overlay.minimap_toggle.setChecked(False)
        self.assertEqual(minimaps, [False])
        self.assertFalse(view.minimap_user_visible)
        self.assertFalse(self.settings.value(MINIMAP_VISIBLE_KEY, True, bool))

        # Navegação entre abas Geral e Atalhos
        self.assertEqual(overlay.active_tab, SETTINGS_TAB_GENERAL)
        self.assertEqual(overlay.pages.currentIndex(), 0)

        overlay.tab_buttons[SETTINGS_TAB_SHORTCUTS].click()
        self.assertEqual(overlay.active_tab, SETTINGS_TAB_SHORTCUTS)
        self.assertEqual(overlay.pages.currentIndex(), 1)
        kbd_texts = {
            lbl.text()
            for lbl in overlay.pages.currentWidget().findChildren(QLabel, "ShortcutKbd")
        }
        self.assertIn("Ctrl+P", kbd_texts)
        self.assertIn("Ctrl+\\", kbd_texts)
        self.assertIn("Ctrl+W", kbd_texts)
        self.assertIn("Ctrl+Tab", kbd_texts)

        overlay.tab_buttons[SETTINGS_TAB_GENERAL].click()
        self.assertEqual(overlay.active_tab, SETTINGS_TAB_GENERAL)
        self.assertEqual(overlay.pages.currentIndex(), 0)

        overlay.cleanup()
        host.close()
        view.close()

    def test_settings_modal_centering_serif_title_focus_trap_and_zero_qdialogs(self) -> None:
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QFont, QKeyEvent
        from PySide6.QtWidgets import QDialog

        from mdnotes import i18n
        from mdnotes.stats_widgets import EDITORIAL_SERIF_FAMILIES
        from mdnotes.window import MainWindow

        prev_lang = i18n.get_language()
        win = MainWindow(settings=self.settings)
        try:
            win.set_folder(self.root)
            for width, height in ((1280, 720), (1440, 900)):
                win.resize(width, height)
                win.show()
                self.app.processEvents()

                for sidebar_visible in (True, False):
                    win.sidebar.setVisible(sidebar_visible)
                    self.app.processEvents()

                    win.open_settings()
                    self.app.processEvents()
                    overlay = win._settings_overlay
                    self.assertTrue(overlay.is_open)
                    self.assertEqual(overlay.width(), win.width())
                    self.assertEqual(overlay.height(), win.height())

                    # Centralização real horizontal e vertical (sidebar aberta ou fechada)
                    modal_cx = overlay.panel.geometry().center().x()
                    modal_cy = overlay.panel.geometry().center().y()
                    overlay_cx = overlay.rect().center().x()
                    overlay_cy = overlay.rect().center().y()
                    self.assertLessEqual(
                        abs(modal_cx - overlay_cx),
                        2,
                        f"Descentralizado em X ({width}x{height}, sidebar={sidebar_visible}): "
                        f"modal_cx={modal_cx}, overlay_cx={overlay_cx}",
                    )
                    self.assertLessEqual(
                        abs(modal_cy - overlay_cy),
                        2,
                        f"Descentralizado em Y ({width}x{height}, sidebar={sidebar_visible}): "
                        f"modal_cy={modal_cy}, overlay_cy={overlay_cy}",
                    )
                    self.assertGreaterEqual(overlay.panel.width(), 880)
                    self.assertLessEqual(overlay.panel.width(), 940)
                    self.assertGreaterEqual(overlay.panel.height(), 540)
                    self.assertLessEqual(overlay.panel.height(), 580)
                    overlay.dismiss()
                    self.app.processEvents()

            # Título serifado reto via helper compartilhado e zero QDialog
            win.open_settings()
            self.app.processEvents()
            overlay = win._settings_overlay
            title_font = overlay.title_label.font()
            self.assertIn(title_font.family(), EDITORIAL_SERIF_FAMILIES)
            self.assertFalse(title_font.italic())
            self.assertEqual(title_font.weight(), QFont.Weight.Normal)
            self.assertEqual(overlay.findChildren(QDialog), [])
            self.assertNotIsInstance(overlay, QDialog)

            # Focus trap interno: Tab e Shift+Tab nunca escapam do modal
            focusables = overlay._focusable_modal_widgets()
            self.assertGreaterEqual(len(focusables), 6)
            visited = []
            for _ in range(len(focusables) + 2):
                tab_ev = QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier
                )
                current = QApplication.focusWidget() or focusables[0]
                QApplication.sendEvent(current, tab_ev)
                self.app.processEvents()
                focused = QApplication.focusWidget()
                self.assertIn(focused, focusables)
                visited.append(focused)
            self.assertGreaterEqual(len(set(visited)), len(focusables))

            back_ev = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier
            )
            QApplication.sendEvent(QApplication.focusWidget() or focusables[0], back_ev)
            self.app.processEvents()
            self.assertIn(QApplication.focusWidget(), focusables)

            overlay.dismiss()
        finally:
            i18n.set_language(prev_lang)
            win.close()
            self.app.processEvents()

    def test_sidebar_settings_button_emits_signal(self) -> None:
        sidebar = Sidebar()
        opened: list[bool] = []
        sidebar.settingsRequested.connect(lambda: opened.append(True))
        sidebar.settings_btn.click()
        self.assertEqual(opened, [True])
        sidebar.close()

    def test_blue_theme_preset_in_settings_and_qss(self) -> None:
        from PySide6.QtWidgets import QWidget

        self.assertIn(theme.BLUE, theme.PALETTES)
        blue_palette = theme.palette(theme.BLUE)
        self.assertEqual(blue_palette.sidebar_bg.upper(), "#2B466C")
        self.assertTrue(theme.is_dark_theme(blue_palette))

        blue_qss = theme.stylesheet(blue_palette)
        self.assertIn("QFrame#TopBar", blue_qss)
        self.assertIn("QFrame#DrawToolbar", blue_qss)
        self.assertIn("#2B466C", blue_qss)

        host = QWidget()
        host.resize(800, 600)
        host.show()
        themes: list[str] = []
        overlay = SettingsDialog(host, theme_name=theme.LIGHT)
        overlay.themeSelected.connect(themes.append)
        overlay.open_settings(theme_name=theme.LIGHT, pen_cursor=PEN_CURSOR_CROSS)
        self.app.processEvents()

        self.assertIn(theme.BLUE, overlay.theme_buttons)
        overlay.theme_buttons[theme.BLUE].click()
        overlay.apply_theme(blue_palette)
        self.assertEqual(themes, [theme.BLUE])
        self.assertTrue(overlay.theme_buttons[theme.BLUE].check_badge.isVisible())
        self.assertFalse(overlay.theme_buttons[theme.LIGHT].check_badge.isVisible())
        self.assertFalse(overlay.theme_buttons[theme.DARK].check_badge.isVisible())

        overlay.cleanup()
        host.close()

    def test_settings_shortcuts_tab_editorial_groups_hairlines_and_live_retranslate(self) -> None:
        from PySide6.QtWidgets import QFrame, QLabel, QWidget

        from mdnotes import i18n
        from mdnotes.settings_dialog import SHORTCUT_GROUPS, SHORTCUT_ITEMS

        prev_lang = i18n.get_language()
        host = QWidget()
        host.resize(1280, 720)
        host.show()
        overlay = SettingsDialog(host, theme_name=theme.LIGHT, language=i18n.LANG_EN)
        try:
            overlay.open_settings(
                theme_name=theme.LIGHT,
                pen_cursor=PEN_CURSOR_DOT,
                language=i18n.LANG_EN,
                default_paper_color=PAPER_CREAM_GOODNOTES,
                minimap_visible=True,
                pomodoro_sound_enabled=True,
            )
            self.app.processEvents()

            # Aba General em inglês
            self.assertEqual(overlay.test_pomodoro_sound_btn.text(), "Test sound")
            self.assertEqual(overlay.paper_buttons[PAPER_CREAM_GOODNOTES].text(), "Cream")
            self.assertEqual(overlay.paper_buttons[PAPER_LIGHT_DEFAULT].text(), "Pure white")

            # Aba Shortcuts: 3 grupos editoriais, divisores hairline e todos os 12 atalhos
            overlay.tab_buttons[SETTINGS_TAB_SHORTCUTS].click()
            self.app.processEvents()
            shortcuts_page = overlay.pages.currentWidget()

            group_labels = shortcuts_page.findChildren(QLabel, "SettingsShortcutGroupLabel")
            self.assertEqual(len(group_labels), len(SHORTCUT_GROUPS))
            self.assertEqual(
                [lbl.text() for lbl in group_labels],
                ["NAVIGATION & TABS", "CREATION & EDITING", "WORKSPACE & INTERFACE"],
            )

            desc_labels = shortcuts_page.findChildren(QLabel, "SettingsShortcutDesc")
            self.assertEqual(len(desc_labels), len(SHORTCUT_ITEMS))

            hairlines = shortcuts_page.findChildren(QFrame, "SettingsSectionDivider")
            expected_hairlines = sum(len(items) - 1 for _g, items in SHORTCUT_GROUPS)
            self.assertEqual(len(hairlines), expected_hairlines)

            kbds = shortcuts_page.findChildren(QLabel, "ShortcutKbd")
            expected_kbds = sum(len(keys) for _d, keys in SHORTCUT_ITEMS)
            self.assertEqual(len(kbds), expected_kbds)

            # Troca ao vivo para pt_BR via botão segmentado -> atualiza General e Shortcuts sem vazamentos
            overlay.tab_buttons[SETTINGS_TAB_GENERAL].click()
            self.app.processEvents()
            overlay.language_buttons[i18n.LANG_PT_BR].click()
            self.app.processEvents()

            self.assertEqual(overlay.title_label.text(), "Configurações")
            self.assertEqual(overlay.tab_buttons[SETTINGS_TAB_GENERAL].text(), "Geral")
            self.assertEqual(overlay.tab_buttons[SETTINGS_TAB_SHORTCUTS].text(), "Atalhos")
            self.assertEqual(overlay.cursor_buttons[PEN_CURSOR_DOT].text(), "Ponto")
            self.assertEqual(overlay.cursor_buttons[PEN_CURSOR_CROSS].text(), "Cruz")
            self.assertEqual(overlay.cursor_buttons[PEN_CURSOR_RING].text(), "Círculo")
            self.assertEqual(overlay.paper_buttons[PAPER_CREAM_GOODNOTES].text(), "Creme")
            self.assertEqual(overlay.paper_buttons[PAPER_LIGHT_DEFAULT].text(), "Branco puro")
            self.assertEqual(overlay.test_pomodoro_sound_btn.text(), "Testar som")
            self.assertNotIn("chime", overlay._pomo_desc_lbl.text().lower())

            # Nenhum corte em botões de segmento/ação em pt_BR
            for btn in (
                *overlay.language_buttons.values(),
                *overlay.cursor_buttons.values(),
                *overlay.paper_buttons.values(),
                overlay.test_pomodoro_sound_btn,
            ):
                self.assertGreaterEqual(btn.width(), btn.sizeHint().width())

            overlay.tab_buttons[SETTINGS_TAB_SHORTCUTS].click()
            self.app.processEvents()
            self.assertEqual(
                [lbl.text() for lbl in group_labels],
                ["NAVEGAÇÃO E ABAS", "CRIAÇÃO E EDIÇÃO", "ESPAÇO DE TRABALHO E INTERFACE"],
            )
            pt_shortcuts_text = " ".join(lbl.text() for lbl in desc_labels)
            self.assertNotIn("Split View", pt_shortcuts_text)
            self.assertNotIn("Quick search", pt_shortcuts_text)
            self.assertNotIn("Open Settings", pt_shortcuts_text)
            self.assertIn("Abrir Configurações", pt_shortcuts_text)
            self.assertIn("Alternar tela dividida", pt_shortcuts_text)

            # Botão Test sound emite sinal corretamente
            tested: list[bool] = []
            overlay.pomodoroSoundTestRequested.connect(lambda: tested.append(True))
            overlay.test_pomodoro_sound_btn.click()
            self.assertEqual(tested, [True])
        finally:
            overlay.cleanup()
            host.close()
            i18n.set_language(prev_lang)


if __name__ == "__main__":
    unittest.main()
