"""Testes de cor de fundo das páginas (.taedraw), contraste adaptativo de pautas e menu de papel."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from mdnotes import storage, theme
from mdnotes.drawing import DrawingCanvas
from mdnotes.drawing.view import DEFAULT_PAPER_COLOR_KEY, DrawingView
from mdnotes.drawing_model import (
    PAGE_TYPE_BLANK,
    PAGE_TYPE_PDF,
    PAPER_CHALKBOARD_GREEN,
    PAPER_CREAM_GOODNOTES,
    PAPER_DARK_DEFAULT,
    PAPER_LIGHT_DEFAULT,
    DrawingPage,
    adaptive_pattern_color,
    dumps_document,
    is_dark_color,
    loads_document,
    relative_luminance,
)


class PaperColorModelAndCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_luminance_and_adaptive_pattern_contrast(self) -> None:
        self.assertFalse(is_dark_color(PAPER_LIGHT_DEFAULT))
        self.assertFalse(is_dark_color(PAPER_CREAM_GOODNOTES))
        self.assertTrue(is_dark_color(PAPER_DARK_DEFAULT))

        # No papel creme (#f8f7e9), a pauta deve ser mais escura que o papel (cinza-chumbo sutil)
        cream_grid = adaptive_pattern_color(PAPER_CREAM_GOODNOTES)
        self.assertLess(relative_luminance(cream_grid), relative_luminance(PAPER_CREAM_GOODNOTES))
        self.assertGreater(relative_luminance(cream_grid), 0.55)

        # No papel escuro (#1e1e1e), a pauta deve ser mais clara que o papel (cinza-grafite sutil)
        dark_grid = adaptive_pattern_color(PAPER_DARK_DEFAULT)
        self.assertGreater(relative_luminance(dark_grid), relative_luminance(PAPER_DARK_DEFAULT))
        self.assertLess(relative_luminance(dark_grid), 0.45)

    def test_taedraw_roundtrip_and_backward_compatibility(self) -> None:
        # Arquivo antigo sem background_color continua carregando como None (padrão do tema)
        legacy = '{"formato":"taedraw","versao":2,"fundo":"dots","pages":[{"page_id":"p1","type":"blank","width":1000,"height":1414,"strokes":[]}]}'
        doc_old = loads_document(legacy)
        self.assertIsNone(doc_old.background_color)
        self.assertIsNone(doc_old.pages[0].background_color)

        # Roundtrip com Creme GoodNotes em página blank e PDF preservado sem background_color
        blank_page = DrawingPage(page_id="p_blank", type=PAGE_TYPE_BLANK, background="grid", background_color=PAPER_CREAM_GOODNOTES)
        pdf_page = DrawingPage(
            page_id="p_pdf",
            type=PAGE_TYPE_PDF,
            pdf_path="doc.pdf",
            pdf_page_index=0,
            background_color=PAPER_CREAM_GOODNOTES,  # deve ser ignorado em PDF
        )
        raw_json = dumps_document(background="grid", pages=[blank_page, pdf_page], background_color=PAPER_CREAM_GOODNOTES)
        parsed = json.loads(raw_json)
        self.assertEqual(parsed["background_color"], PAPER_CREAM_GOODNOTES)
        self.assertEqual(parsed["pages"][0]["background_color"], PAPER_CREAM_GOODNOTES)
        self.assertNotIn("background_color", parsed["pages"][1])

        reloaded = loads_document(raw_json)
        self.assertEqual(reloaded.background, "grid")
        self.assertEqual(reloaded.background_color, PAPER_CREAM_GOODNOTES)
        self.assertEqual(reloaded.pages[0].background_color, PAPER_CREAM_GOODNOTES)
        self.assertIsNone(reloaded.pages[1].background_color)

    def test_canvas_applies_paper_color_only_to_blank_pages_and_adapts_ink_surface(self) -> None:
        canvas = DrawingCanvas()
        canvas.set_theme(theme.palette(theme.LIGHT))

        blank = DrawingPage(page_id="b1", type=PAGE_TYPE_BLANK)
        pdf = DrawingPage(page_id="p1", type=PAGE_TYPE_PDF, pdf_path="fake.pdf", pdf_page_index=0)
        canvas.load_document(loads_document(dumps_document(pages=[blank, pdf])))

        canvas.set_background("grid")
        canvas.set_background_color(PAPER_CREAM_GOODNOTES)
        self.assertEqual(canvas._pages[0].effective_paper_color(), PAPER_CREAM_GOODNOTES)
        self.assertFalse(canvas._pages[0].is_dark_surface())
        # Página PDF mantém fundo branco original
        self.assertEqual(canvas._pages[1].effective_paper_color(), "#ffffff")

        # Papel escuro fixo no tema claro ativa superfície escura (tinta "ink" fica clara automaticamente)
        canvas.set_background_color(PAPER_DARK_DEFAULT)
        self.assertEqual(canvas._pages[0].effective_paper_color(), PAPER_DARK_DEFAULT)
        self.assertTrue(canvas._pages[0].is_dark_surface())
        self.assertEqual(canvas._pages[1].effective_paper_color(), "#ffffff")

        # Voltar para None segue o tema atual
        canvas.set_background_color(None)
        self.assertEqual(canvas._pages[0].effective_paper_color(), "#ffffff")
        canvas.set_theme(theme.palette(theme.DARK))
        self.assertEqual(canvas._pages[0].effective_paper_color(), PAPER_DARK_DEFAULT)

        canvas.close()
        canvas.deleteLater()

    def test_storage_create_drawing_defaults_to_cream_and_accepts_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            default_path = storage.create_drawing(Path(tmp), "CadernoPadrao")
            default_doc = loads_document(storage.read_note(default_path))
            self.assertEqual(default_doc.background_color, "#faf6ee")
            self.assertEqual(default_doc.pages[0].background_color, PAPER_CREAM_GOODNOTES)

            theme_path = storage.create_drawing(Path(tmp), "CadernoTema", background_color=None)
            theme_doc = loads_document(storage.read_note(theme_path))
            self.assertIsNone(theme_doc.background_color)
            self.assertIsNone(theme_doc.pages[0].background_color)

    def test_paginated_page_clips_strokes_beyond_page_bounds(self) -> None:
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QGraphicsItem

        from mdnotes.drawing_model import Stroke

        canvas = DrawingCanvas()
        canvas.set_theme(theme.palette(theme.LIGHT))
        page = DrawingPage(page_id="p1", type=PAGE_TYPE_BLANK, width=200.0, height=200.0, background="plain")
        canvas.load_document(loads_document(dumps_document(pages=[page], background="plain")))
        pi = canvas._pages[0]

        self.assertTrue(bool(pi.flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape))
        self.assertEqual(pi.shape().boundingRect(), QRectF(0.0, 0.0, 200.0, 200.0))

        # Traço vermelho forte atravessando a borda direita da folha
        stroke = Stroke(
            id="s_bleed",
            color="#ff0000",
            width=12.0,
            highlighter=False,
            points=[[180.0, 100.0, 1.0], [220.0, 100.0, 1.0]],
        )
        canvas.add_stroke(stroke, page_id="p1")
        # Os dados originais do traço são preservados intactos
        self.assertEqual(len(canvas._items["s_bleed"].stroke.points), 2)
        self.assertAlmostEqual(canvas._items["s_bleed"].stroke.points[1][0], 220.0)

        # Renderiza uma faixa que cobre a borda direita (x=190..230) sobre fundo azul puro
        img = QImage(60, 40, QImage.Format.Format_ARGB32)
        img.fill(QColor("#0000ff"))
        painter = QPainter(img)
        canvas._scene.render(
            painter,
            target=QRectF(0.0, 0.0, 60.0, 40.0),
            source=QRectF(180.0, 80.0, 60.0, 40.0),
        )
        painter.end()

        # Dentro da folha (x=190 -> img x=10) deve haver tinta vermelha; fora da folha (x=215 -> img x=35) não
        inside = QColor(img.pixel(10, 20))
        outside = QColor(img.pixel(35, 20))
        self.assertGreater(inside.red(), 200)
        self.assertLess(outside.red(), 40)

        # No modo infinito o clipping de folha é desativado
        canvas.load_document(loads_document(dumps_document(pages=[page], background="plain", mode="infinite")))
        self.assertFalse(bool(canvas._pages[0].flags() & QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape))

        canvas.close()
        canvas.deleteLater()


class PaperColorPopoverAndPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_page_popover_presets_custom_hex_new_page_and_global_pref(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = str(root / "prefs.ini")
            settings = QSettings(settings_file, QSettings.Format.IniFormat)
            drawing_path = storage.create_drawing(root, "PapelTeste")

            view = DrawingView(autosave_ms=50, settings=settings)
            self.assertEqual(view.default_paper_color, PAPER_CREAM_GOODNOTES)
            view.resize(900, 700)
            view.apply_theme(theme.palette(theme.LIGHT))
            view.load_file(drawing_path)

            # Overlay embutido (nunca Qt.Popup)
            self.assertIs(view.page_popover.parent(), view)
            self.assertFalse(bool(view.page_popover.windowFlags() & Qt.WindowType.Popup))

            # Abre popover via botão de fundo e escolhe quadriculado + Creme GoodNotes
            view.bg_btn.click()
            self.assertFalse(view.page_popover.isHidden())
            view.page_popover.pattern_btns["grid"].click()
            view.page_popover.paper_preset_btns["Creme"].click()

            self.assertEqual(view.canvas.background, "grid")
            self.assertEqual(view.canvas.background_color, PAPER_CREAM_GOODNOTES)
            self.assertEqual(view.default_paper_color, PAPER_CREAM_GOODNOTES)
            self.assertEqual(settings.value(DEFAULT_PAPER_COLOR_KEY, "", str), PAPER_CREAM_GOODNOTES)

            # Nova página (+ Página) já nasce com o papel Creme GoodNotes
            new_page = view.insert_blank_page_after_current()
            self.assertEqual(new_page.background_color, PAPER_CREAM_GOODNOTES)

            # Salva e verifica no arquivo .taedraw
            self.assertTrue(view.flush())
            reloaded = loads_document(storage.read_note(drawing_path))
            self.assertEqual(reloaded.background, "grid")
            self.assertEqual(reloaded.background_color, PAPER_CREAM_GOODNOTES)
            self.assertEqual(reloaded.pages[1].background_color, PAPER_CREAM_GOODNOTES)

            # Cor customizada via seletor HSV embutido em modo "paper"
            view.page_popover.custom_color_btn.click()
            self.assertFalse(view.color_popover.isHidden())
            self.assertEqual(view._color_popover_mode, "paper")
            view.color_popover.set_color("#e8f0fe", emit=True)
            view.hide_color_popover()
            self.assertEqual(view.canvas.background_color, "#e8f0fe")
            self.assertEqual(view.default_paper_color, "#e8f0fe")

            # Reset no seletor volta para Padrão do Tema (None)
            view.open_paper_color_popover()
            view.color_popover.reset_btn.click()
            self.assertIsNone(view.canvas.background_color)
            self.assertIsNone(view.default_paper_color)

            # Define novamente Creme e confirma restauração em nova instância de DrawingView
            view.set_paper_color(PAPER_CREAM_GOODNOTES, persist=True)
            view.close()
            view.deleteLater()

            settings2 = QSettings(settings_file, QSettings.Format.IniFormat)
            view2 = DrawingView(autosave_ms=50, settings=settings2)
            self.assertEqual(view2.default_paper_color, PAPER_CREAM_GOODNOTES)
            view2.close()
            view2.deleteLater()

    def test_canvas_desk_vs_paper_contrast_and_page_shadow(self) -> None:
        canvas = DrawingCanvas()
        canvas.set_theme(theme.palette(theme.LIGHT))
        canvas.load_document(
            loads_document(
                dumps_document(
                    pages=[DrawingPage(page_id="p1")],
                    background="plain",
                    background_color=PAPER_CREAM_GOODNOTES,
                )
            )
        )
        self.assertEqual(canvas._gutter, "#EAE6DE")
        self.assertNotEqual(canvas._gutter.lower(), canvas._pages[0].effective_paper_color().lower())
        self.assertAlmostEqual(canvas._scene.sceneRect().top(), -24.0, places=1)
        self.assertIsNone(canvas._pages[0].graphicsEffect())
        self.assertTrue(canvas._pages[0].has_page_shadow)

        canvas.set_theme(theme.palette(theme.DARK))
        self.assertEqual(canvas._gutter, "#13151A")
        self.assertNotEqual(canvas._gutter.lower(), PAPER_DARK_DEFAULT.lower())
        self.assertIsNone(canvas._pages[0].graphicsEffect())
        self.assertTrue(canvas._pages[0].has_page_shadow)

        canvas.set_theme(theme.palette(theme.BLUE))
        self.assertEqual(canvas._gutter, "#1C1F24")
        self.assertNotEqual(canvas._gutter.lower(), canvas._pages[0].effective_paper_color().lower())
        self.assertTrue(canvas._pages[0].has_page_shadow)

        # QSS do viewport acompanha os 3 temas
        self.assertIn("background: #EAE6DE;", theme.stylesheet(theme.palette(theme.LIGHT)))
        self.assertIn("background: #13151A;", theme.stylesheet(theme.palette(theme.DARK)))
        self.assertIn("background: #1C1F24;", theme.stylesheet(theme.palette(theme.BLUE)))

        # No modo infinito a sombra projetada da folha é desabilitada
        canvas.load_document(
            loads_document(
                dumps_document(
                    pages=[DrawingPage(page_id="p1")],
                    background="plain",
                    mode="infinite",
                )
            )
        )
        self.assertIsNone(canvas._pages[0].graphicsEffect())
        self.assertFalse(canvas._pages[0].has_page_shadow)
        canvas.deleteLater()

    def test_widescreen_fit_width_and_smooth_wheel_zoom(self) -> None:
        canvas = DrawingCanvas()
        canvas.load_document(
            loads_document(dumps_document(pages=[DrawingPage(page_id="p1")]))
        )
        for vp_w in (1280, 1920):
            canvas.resize(vp_w, 800)
            canvas.show()
            self._app.processEvents()
            canvas.reset_view(scroll_to_top=True)
            actual_vp_w = float(canvas.viewport().width())
            rendered_page_w = canvas._pages[0].page.width * canvas.scale_factor
            fill_ratio = rendered_page_w / actual_vp_w
            self.assertGreaterEqual(fill_ratio, 0.75)
            self.assertLessEqual(fill_ratio, 0.82)

        before = canvas.scale_factor
        wheel = QWheelEvent(
            QPointF(200.0, 200.0),
            QPointF(200.0, 200.0),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(wheel)
        step_ratio = canvas.scale_factor / before
        self.assertGreaterEqual(step_ratio, 1.05)
        self.assertLessEqual(step_ratio, 1.08)

        canvas.close()
        canvas.deleteLater()

    def test_soft_vertical_and_horizontal_wheel_scroll(self) -> None:
        canvas = DrawingCanvas()
        canvas.load_document(
            loads_document(
                dumps_document(
                    pages=[DrawingPage(page_id="p1"), DrawingPage(page_id="p2")]
                )
            )
        )
        canvas.resize(1280, 700)
        canvas.show()
        self._app.processEvents()
        canvas.reset_view(scroll_to_top=True)

        vbar = canvas.verticalScrollBar()
        hbar = canvas.horizontalScrollBar()
        start_v = vbar.value()

        # 1) Notch padrão (-120) desloca verticalScrollBar de forma ágil (~160 px)
        notch_down = QWheelEvent(
            QPointF(200.0, 200.0),
            QPointF(200.0, 200.0),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(notch_down)
        delta_v = vbar.value() - start_v
        self.assertGreaterEqual(delta_v, 140)
        self.assertLessEqual(delta_v, 180)

        # 1b) Mouse discreto no Linux/Wayland (NoScrollPhase com pixelDelta pequeno + angleDelta=-120)
        # deve ignorar o pixelDelta pequeno e usar o passo cheio do angleDelta
        v_before_wayland = vbar.value()
        wayland_mouse = QWheelEvent(
            QPointF(200.0, 200.0),
            QPointF(200.0, 200.0),
            QPoint(0, -15),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(wayland_mouse)
        self.assertEqual(vbar.value() - v_before_wayland, delta_v)

        # 2) Mesmo com zoom maior (2x), o deslocamento em pixels do viewport permanece consistente
        canvas.zoom_by(2.0)
        v_after_zoom = vbar.value()
        canvas.wheelEvent(notch_down)
        self.assertEqual(vbar.value() - v_after_zoom, delta_v)

        # 3) Shift+Scroll desloca horizontalmente sem alterar a rolagem vertical
        v_before_shift = vbar.value()
        h_before_shift = hbar.value()
        shift_scroll = QWheelEvent(
            QPointF(200.0, 200.0),
            QPointF(200.0, 200.0),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ShiftModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(shift_scroll)
        self.assertEqual(vbar.value(), v_before_shift)
        self.assertGreaterEqual(hbar.value() - h_before_shift, 140)
        self.assertLessEqual(hbar.value() - h_before_shift, 180)

        # 4) Touchpad contínuo (ScrollUpdate + pixelDelta) aplica deslocamento proporcional 1:1
        v_before_px = vbar.value()
        px_scroll = QWheelEvent(
            QPointF(200.0, 200.0),
            QPointF(200.0, 200.0),
            QPoint(0, -40),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        canvas.wheelEvent(px_scroll)
        self.assertEqual(vbar.value() - v_before_px, 40)

        # 5) Ctrl+Scroll continua fazendo zoom normalmente
        scale_before = canvas.scale_factor
        ctrl_zoom = QWheelEvent(
            QPointF(200.0, 200.0),
            QPointF(200.0, 200.0),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ControlModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        canvas.wheelEvent(ctrl_zoom)
        self.assertGreater(canvas.scale_factor, scale_before)

        canvas.close()
        canvas.deleteLater()

    def test_grid_pattern_subdivides_into_four_while_lines_stay_unchanged(self) -> None:
        from mdnotes.drawing.tiles import clear_pattern_tile_cache, pattern_tile_pixmap

        clear_pattern_tile_cache()
        paper = "#ffffff"
        grid_color = "#888888"
        grid_img = pattern_tile_pixmap("grid", paper, grid_color, spacing=48).toImage()
        lines_img = pattern_tile_pixmap("lines", paper, grid_color, spacing=48).toImage()

        # Em 2x DPR, a linha intermediária (step/2 = 24 lógicos -> ~47px físicos) existe no grid,
        # mas NÃO existe no padrão pautado ("lines").
        mid_row = grid_img.height() // 2 - 1
        mid_col = grid_img.width() // 2 - 1
        self.assertNotEqual(grid_img.pixelColor(10, mid_row).name().lower(), paper)
        self.assertNotEqual(grid_img.pixelColor(mid_col, 10).name().lower(), paper)
        self.assertEqual(lines_img.pixelColor(10, mid_row).name().lower(), paper)

    def test_page_popover_redesign_visual_previews_segmented_spacing_and_swatches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat)
            drawing_path = storage.create_drawing(root, "PopoverRedesign")

            light_qss = theme.stylesheet(theme.palette(theme.LIGHT))
            dark_qss = theme.stylesheet(theme.palette(theme.DARK))
            self.assertIn("QFrame#PagePopover", light_qss)
            self.assertIn("#F8F6F1", light_qss)
            self.assertIn("#DCD9D0", light_qss)
            self.assertIn("#222630", dark_qss)
            self.assertIn("#2E3340", dark_qss)
            self.assertIn("QToolButton#PagePatternCard", light_qss)
            self.assertIn("QFrame#PageSegmentBar", light_qss)
            self.assertIn("QToolButton#PageSwatchBtn", light_qss)

            view = DrawingView(autosave_ms=50, settings=settings)
            view.resize(960, 720)
            view.setStyleSheet(light_qss)
            view.apply_theme(theme.palette(theme.LIGHT))
            view.load_file(drawing_path)
            view.show()
            self._app.processEvents()

            pop = view.page_popover
            self.assertEqual(pop.objectName(), "PagePopover")
            self.assertEqual(pop.width(), 248)
            self.assertEqual(pop._title_label.text(), "Page")
            self.assertEqual(pop.header_divider.objectName(), "PagePopoverDivider")

            # Abre o popover Página pelo botão da barra de ferramentas
            view.bg_btn.click()
            self._app.processEvents()
            self.assertTrue(pop.isVisible())

            # Grade 2x2 de cards visuais para os 4 estilos
            expected_patterns = (
                ("plain", "Blank"),
                ("dots", "Dotted"),
                ("lines", "Ruled"),
                ("grid", "Grid"),
            )
            preview_images = []
            for key, label in expected_patterns:
                btn = pop.pattern_btns[key]
                self.assertEqual(btn.objectName(), "PagePatternCard")
                self.assertEqual(btn.text(), label)
                self.assertEqual(btn.toolButtonStyle(), Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                self.assertFalse(btn.icon().isNull())
                preview_images.append(btn.icon().pixmap(btn.iconSize()).toImage())

                btn.click()
                self._app.processEvents()
                self.assertEqual(view.canvas.background, key)
                self.assertTrue(btn.isChecked())
                for other_key, other_btn in pop.pattern_btns.items():
                    if other_key != key:
                        self.assertFalse(other_btn.isChecked())

            # Cada estilo gera uma miniatura visual distinta
            for i in range(len(preview_images)):
                for j in range(i + 1, len(preview_images)):
                    self.assertNotEqual(preview_images[i], preview_images[j])

            # Segmented control de espaçamento (Narrow, Default, Wide)
            self.assertEqual(pop.spacing_seg_bar.objectName(), "PageSegmentBar")
            for spacing_val, label in ((32, "Narrow"), (48, "Default"), (64, "Wide")):
                btn = pop.spacing_btns[spacing_val]
                self.assertIs(btn.parent(), pop.spacing_seg_bar)
                self.assertEqual(btn.objectName(), "PageSegmentBtn")
                self.assertEqual(btn.text(), label)
                btn.click()
                self._app.processEvents()
                self.assertEqual(view.canvas.grid_spacing, spacing_val)
                self.assertTrue(btn.isChecked())
                self.assertEqual(pop.spacing_value_label.text(), f"{spacing_val} px")

            # Swatches circulares nítidos + código hex monoespaçado à direita
            for label, expected_hex in (
                ("Creme", PAPER_CREAM_GOODNOTES.upper()),
                ("Branco", PAPER_LIGHT_DEFAULT.upper()),
                ("Escuro", PAPER_DARK_DEFAULT.upper()),
                ("Lousa", PAPER_CHALKBOARD_GREEN.upper()),
                ("Tema", "Theme"),
            ):
                btn = pop.paper_preset_btns[label]
                self.assertEqual(btn.objectName(), "PageSwatchBtn")
                self.assertGreaterEqual(btn.iconSize().width(), 22)
                before_img = btn.icon().pixmap(btn.iconSize()).toImage()
                was_checked = btn.isChecked()
                btn.click()
                self._app.processEvents()
                self.assertTrue(btn.isChecked())
                self.assertEqual(pop.paper_color_value_label.text(), expected_hex)
                if not was_checked:
                    after_img = btn.icon().pixmap(btn.iconSize()).toImage()
                    self.assertNotEqual(before_img, after_img)

            # Alternar tema escuro mantém ícones e seleções válidos
            view.setStyleSheet(dark_qss)
            view.apply_theme(theme.palette(theme.DARK))
            self._app.processEvents()
            for btn in pop.pattern_btns.values():
                self.assertFalse(btn.icon().isNull())

            view.close()
            view.deleteLater()
            self._app.processEvents()

    def test_grid_lines_uniform_weight_and_color_at_fractional_zoom(self) -> None:
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QImage, QPainter

        from mdnotes.drawing.tiles import draw_pixel_aligned_grid

        img = QImage(420, 420, QImage.Format.Format_ARGB32)
        img.fill(QColor("#ffffff"))
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(1.21, 1.21)
        draw_pixel_aligned_grid(
            painter,
            QRectF(0.0, 0.0, 320.0, 320.0),
            "#ffffff",
            "#d6d5d0",
            spacing=48,
        )
        painter.end()

        # Amostra uma linha horizontal longe de linhas da grade (y=10) para inspecionar linhas verticais
        v_runs: list[tuple[int, set[str]]] = []
        run_len = 0
        run_colors: set[str] = set()
        for x in range(1, 380):
            c = img.pixelColor(x, 10).name()
            if c != "#ffffff":
                run_len += 1
                run_colors.add(c)
            elif run_len:
                v_runs.append((run_len, run_colors))
                run_len = 0
                run_colors = set()

        # Amostra uma coluna vertical longe de linhas da grade (x=10) para inspecionar linhas horizontais
        h_runs: list[tuple[int, set[str]]] = []
        run_len = 0
        run_colors = set()
        for y in range(1, 380):
            c = img.pixelColor(10, y).name()
            if c != "#ffffff":
                run_len += 1
                run_colors.add(c)
            elif run_len:
                h_runs.append((run_len, run_colors))
                run_len = 0
                run_colors = set()

        self.assertGreaterEqual(len(v_runs), 10)
        self.assertGreaterEqual(len(h_runs), 10)
        for width, colors in v_runs + h_runs:
            self.assertEqual(width, 1)
            self.assertEqual(colors, {"#d6d5d0"})


if __name__ == "__main__":
    unittest.main()
