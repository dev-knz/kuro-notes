"""Testes para folha padrão espaçosa (1240x1754), exclusão de página e modo Quadro Infinito."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent, QPointingDevice, QTabletEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from mdnotes import storage, theme
from mdnotes.drawing import PATTERN_SPACING, TOOL_HAND, TOOL_PEN
from mdnotes.drawing.view import DrawingView
from mdnotes.drawing_model import (
    DEFAULT_BLANK_PAGE_HEIGHT,
    MODE_INFINITE,
    MODE_PAGED,
    PAGE_WIDTH,
    WIDTH_MEDIUM,
    WIDTH_THIN,
    Stroke,
    dumps_document,
    loads_document,
)
from mdnotes.pdf_engine import EXPORT_PATTERN_SPACING
from mdnotes.sidebar import Sidebar


def _tablet_ev(
    etype: QEvent.Type,
    x: float,
    y: float,
    pressure: float,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
) -> QTabletEvent:
    pos = QPointF(x, y)
    buttons = Qt.MouseButton.NoButton if etype == QEvent.Type.TabletRelease else button
    return QTabletEvent(
        etype,
        QPointingDevice.primaryPointingDevice(),
        pos,
        pos,
        pressure,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        Qt.KeyboardModifier.NoModifier,
        button,
        buttons,
    )


class StandardPageAndDeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.view = DrawingView(use_opengl=False, autosave_ms=20, settings=self.settings)
        self.view.resize(960, 720)
        self.view.apply_theme(theme.palette(theme.LIGHT))
        self.view.show()
        self._app.processEvents()

    def tearDown(self) -> None:
        import gc

        self.view.close()
        self.view.deleteLater()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def test_goodnotes_a4_defaults_grid_spacing_pen_widths_and_legacy_compat(self) -> None:
        self.assertEqual(PAGE_WIDTH, 1240.0)
        self.assertEqual(DEFAULT_BLANK_PAGE_HEIGHT, 1754.0)
        self.assertAlmostEqual(DEFAULT_BLANK_PAGE_HEIGHT / PAGE_WIDTH, 1.4145, places=3)
        self.assertEqual(PATTERN_SPACING, 48.0)
        self.assertEqual(EXPORT_PATTERN_SPACING, 48.0)
        self.assertEqual(WIDTH_THIN, 2.2)
        self.assertEqual(WIDTH_MEDIUM, 3.5)

        # Nova folha já nasce com 1240 x 1754
        path = storage.create_drawing(self.root, "PadraoA4")
        self.view.load_file(path)
        cur = self.view.canvas.current_page_item()
        assert cur is not None
        self.assertEqual((cur.page.width, cur.page.height), (1240.0, 1754.0))

        # + Página também nasce com 1240 x 1754
        p2 = self.view.insert_blank_page_after_current()
        self.assertEqual((p2.width, p2.height), (1240.0, 1754.0))

        # Retrocompatibilidade: arquivos legados preservam suas dimensões salvas no JSON
        for old_w, old_h in ((1000.0, 1414.0), (1120.0, 1584.0)):
            legacy_json = json.dumps(
                {
                    "formato": "taedraw",
                    "versao": 2,
                    "fundo": "dots",
                    "pages": [
                        {
                            "page_id": "p1",
                            "type": "blank",
                            "width": old_w,
                            "height": old_h,
                            "strokes": [],
                            "images": [],
                        }
                    ],
                }
            )
            doc = loads_document(legacy_json)
            self.assertEqual(len(doc.pages), 1)
            self.assertEqual((doc.pages[0].width, doc.pages[0].height), (old_w, old_h))

    def test_page_popover_is_minimal_without_size_or_orientation_selectors(self) -> None:
        pop = self.view.page_popover
        self.assertFalse(hasattr(pop, "size_section"))
        self.assertFalse(hasattr(pop, "page_size_btns"))
        self.assertFalse(hasattr(pop, "orientation_btns"))
        self.assertFalse(hasattr(pop, "mode_btns"))
        self.assertFalse(hasattr(self.view, "set_current_page_size"))
        self.assertFalse(hasattr(self.view, "set_current_page_orientation"))

        # Mantém estilo da folha e cor do papel (incluindo Creme GoodNotes #f8f7e9)
        self.assertEqual(set(pop.pattern_btns.keys()), {"plain", "dots", "lines", "grid"})
        self.assertIn("Creme", pop.paper_preset_btns)

    def test_remove_current_page_confirmation_and_undo(self) -> None:
        path = storage.create_drawing(self.root, "RemoverPagina")
        self.view.load_file(path)

        # Com apenas 1 página, botão fica desabilitado e não remove
        self.assertFalse(self.view.remove_page_btn.isEnabled())
        self.assertFalse(self.view.remove_current_page(confirm=False))
        self.assertEqual(self.view.canvas.page_count, 1)

        # Insere uma 2ª página e desenha um traço nela
        p2 = self.view.insert_blank_page_after_current()
        self.assertIsNotNone(p2)
        p2_id = p2.page_id
        self.assertEqual(self.view.canvas.page_count, 2)
        self.assertTrue(self.view.remove_page_btn.isEnabled())

        stroke = Stroke(
            id="s_test_remove",
            color="ink",
            width=3.5,
            highlighter=False,
            points=[(100.0, 100.0, 0.5), (220.0, 140.0, 0.5)],
        )
        self.view.canvas.add_stroke(stroke, page_id=p2_id)
        self.assertEqual(self.view.canvas.page_stroke_count(p2_id), 1)

        # Se o usuário cancelar a confirmação, a página não é removida
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as mock_q:
            self.assertFalse(self.view.remove_current_page(confirm=True))
            mock_q.assert_called_once()
        self.assertEqual(self.view.canvas.page_count, 2)

        # Se confirmar, a página é removida e Ctrl+Z restaura página + traços
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as mock_q:
            self.assertTrue(self.view.remove_current_page(confirm=True))
            mock_q.assert_called_once()
        self.assertEqual(self.view.canvas.page_count, 1)
        self.assertFalse(self.view.remove_page_btn.isEnabled())

        self.view.undo()
        self.assertEqual(self.view.canvas.page_count, 2)
        self.assertEqual(self.view.canvas.page_stroke_count(p2_id), 1)

    def test_grid_spacing_model_legacy_compat_and_popover_persistence(self) -> None:
        # 1. Retrocompatibilidade: arquivos legados (v1 e v2) sem grid_spacing carregam com 48 px
        legacy_v2 = json.dumps(
            {
                "formato": "taedraw",
                "versao": 2,
                "fundo": "lines",
                "pages": [{"page_id": "p1", "type": "blank", "width": 1240, "height": 1754, "strokes": []}],
            }
        )
        doc_v2 = loads_document(legacy_v2)
        self.assertEqual(doc_v2.grid_spacing, 48)
        self.assertIsNone(doc_v2.pages[0].grid_spacing)

        legacy_v1 = json.dumps({"formato": "taedraw", "versao": 1, "fundo": "grid", "tracos": []})
        doc_v1 = loads_document(legacy_v1)
        self.assertEqual(doc_v1.grid_spacing, 48)

        # 2. Roundtrip explícito com 32 px e 64 px + clamp de valores extremos
        raw_64 = dumps_document([], background="lines", grid_spacing=64)
        self.assertEqual(json.loads(raw_64)["grid_spacing"], 64)
        self.assertEqual(loads_document(raw_64).grid_spacing, 64)
        self.assertEqual(loads_document(dumps_document([], grid_spacing=999)).grid_spacing, 128)
        self.assertEqual(loads_document(dumps_document([], grid_spacing=2)).grid_spacing, 16)

        # 3. Seletor no PageStylePopover atualiza o canvas em tempo real e salva no arquivo
        path = storage.create_drawing(self.root, "PautaLarga")
        self.view.load_file(path)
        self.assertEqual(self.view.canvas.grid_spacing, 48)
        cur = self.view.canvas.current_page_item()
        assert cur is not None
        self.assertEqual(cur.effective_grid_spacing(), 48)

        pop = self.view.page_popover
        self.assertEqual(set(pop.spacing_btns.keys()), {32, 48, 64})
        self.assertTrue(pop.spacing_btns[48].isChecked())
        self.assertEqual(pop.spacing_value_label.text(), "48 px")

        # Seleciona Larga (64 px)
        pop.spacing_btns[64].click()
        self.assertEqual(self.view.canvas.grid_spacing, 64)
        self.assertEqual(cur.effective_grid_spacing(), 64)
        self.assertTrue(pop.spacing_btns[64].isChecked())
        self.assertFalse(pop.spacing_btns[48].isChecked())
        self.assertEqual(pop.spacing_value_label.text(), "64 px")
        self.assertTrue(self.view.flush())

        reloaded = loads_document(storage.read_note(path))
        self.assertEqual(reloaded.grid_spacing, 64)

        # Recarrega o arquivo e seleciona Estreita (32 px)
        self.view.load_file(path)
        self.assertEqual(self.view.canvas.grid_spacing, 64)
        self.assertTrue(pop.spacing_btns[64].isChecked())
        pop.spacing_btns[32].click()
        self.assertEqual(self.view.canvas.grid_spacing, 32)
        self.assertEqual(pop.spacing_value_label.text(), "32 px")
        self.assertTrue(self.view.flush())
        self.assertEqual(loads_document(storage.read_note(path)).grid_spacing, 32)


class InfiniteCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.view = DrawingView(use_opengl=False, autosave_ms=20, settings=self.settings)
        self.view.resize(960, 720)
        self.view.apply_theme(theme.palette(theme.LIGHT))
        self.view.show()
        self._app.processEvents()

    def tearDown(self) -> None:
        import gc

        self.view.close()
        self.view.deleteLater()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def test_infinite_mode_json_roundtrip_and_storage_detection(self) -> None:
        raw_inf = dumps_document([], mode=MODE_INFINITE)
        parsed = json.loads(raw_inf)
        self.assertEqual(parsed.get("mode"), MODE_INFINITE)
        doc_inf = loads_document(raw_inf)
        self.assertEqual(doc_inf.mode, MODE_INFINITE)

        # Padrão / legado continua "paged"
        raw_paged = dumps_document([])
        self.assertNotIn("mode", json.loads(raw_paged))
        self.assertEqual(loads_document(raw_paged).mode, MODE_PAGED)

        # Storage cria e detecta quadro infinito vs. paginado
        p_inf = storage.create_drawing(self.root, "Livre", mode=MODE_INFINITE)
        p_paged = storage.create_drawing(self.root, "Caderno")
        self.assertTrue(storage.is_infinite_drawing(p_inf))
        self.assertFalse(storage.is_infinite_drawing(p_paged))

    def test_sidebar_creates_infinite_board_and_renders_distinct_icon(self) -> None:
        p_inf = storage.create_drawing(self.root, "MapaMental", mode=MODE_INFINITE)
        p_paged = storage.create_drawing(self.root, "NotasAula")

        sidebar = Sidebar()
        sidebar.apply_theme(theme.palette(theme.LIGHT), is_dark=False)
        sidebar.set_folder(self.root)
        sidebar.set_notes([p_inf, p_paged], p_inf)

        requested: list[Path] = []
        sidebar.newInfiniteDrawingRequested.connect(requested.append)
        sidebar.new_btn.click()
        self._app.processEvents()
        self.assertTrue(sidebar.new_menu.isVisible())
        sidebar.new_infinite_action.trigger()
        sidebar.new_menu.close()
        self.assertEqual(requested, [self.root])

        item_inf = sidebar._item_for(p_inf)
        item_paged = sidebar._item_for(p_paged)
        assert item_inf is not None and item_paged is not None
        pm_inf = item_inf.icon(0).pixmap(16, 16).toImage()
        pm_paged = item_paged.icon(0).pixmap(16, 16).toImage()
        self.assertNotEqual(pm_inf, pm_paged)

        sidebar.close()
        sidebar.deleteLater()
        self._app.processEvents()

    def test_toolbar_and_popover_adapt_to_paged_vs_infinite(self) -> None:
        # Caderno paginado: controles de paginação visíveis
        p_paged = storage.create_drawing(self.root, "Paginado")
        self.view.load_file(p_paged)
        self.assertFalse(self.view.canvas.is_infinite)
        self.assertTrue(self.view.add_page_btn.isVisible())
        self.assertTrue(self.view.remove_page_btn.isVisible())
        self.assertTrue(self.view.page_label.isVisible())

        # Quadro infinito: controles de paginação ocultos; pauta e cor do papel disponíveis
        p_inf = storage.create_drawing(self.root, "Infinito", mode=MODE_INFINITE)
        self.view.load_file(p_inf)
        self.assertTrue(self.view.canvas.is_infinite)
        self.assertFalse(self.view.add_page_btn.isVisible())
        self.assertFalse(self.view.remove_page_btn.isVisible())
        self.assertFalse(self.view.page_label.isVisible())
        self.view.show_page_popover()
        self.assertTrue(self.view.page_popover.pattern_btns["grid"].isVisible())
        self.assertTrue(self.view.page_popover.paper_preset_btns["Creme"].isVisible())

        # Alterar cor/pauta no quadro infinito persiste mantendo mode="infinite"
        self.view.page_popover.pattern_btns["grid"].click()
        self.view.page_popover.paper_preset_btns["Creme"].click()
        self.assertTrue(self.view.flush())
        reloaded = loads_document(storage.read_note(p_inf))
        self.assertEqual(reloaded.mode, MODE_INFINITE)
        self.assertEqual(reloaded.background, "grid")
        self.assertEqual(reloaded.background_color, "#faf6ee")

    def test_infinite_canvas_auto_centers_on_open_and_reset_view(self) -> None:
        # 1) Quadro infinito vazio: ao abrir, centraliza automaticamente em (0, 0)
        p_empty = storage.create_drawing(self.root, "InfinitoVazio", mode=MODE_INFINITE)
        self.view.load_file(p_empty)
        c = self.view.canvas
        vp = c.viewport()
        center_empty = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        self.assertAlmostEqual(center_empty.x(), 0.0, delta=4.0)
        self.assertAlmostEqual(center_empty.y(), 0.0, delta=4.0)

        # 2) Desenhar em coordenadas negativas (-600, -400), salvar e reabrir: centraliza nos traços
        c.begin_stroke(QPointF(-650.0, -420.0), 0.6)
        c.extend_stroke(QPointF(-550.0, -380.0), 0.6)
        stroke = c.end_stroke()
        assert stroke is not None
        self.assertTrue(all(x < 0.0 and y < 0.0 for x, y, _ in stroke.points))
        self.assertTrue(self.view.flush())

        # Reabre o arquivo salvo: câmera já inicia centrada na bounding box dos traços
        self.view.load_file(p_empty)
        center_on_open = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        self.assertAlmostEqual(center_on_open.x(), -600.0, delta=20.0)
        self.assertAlmostEqual(center_on_open.y(), -400.0, delta=20.0)

        # Mesmo após navegar para longe e dar zoom, clicar em 100% / Centralizar volta para os traços
        c.zoom_by(2.0)
        c.centerOn(2000.0, 2000.0)
        self.view.reset_zoom_btn.click()
        center_after_reset = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        self.assertAlmostEqual(center_after_reset.x(), -600.0, delta=20.0)
        self.assertAlmostEqual(center_after_reset.y(), -400.0, delta=20.0)

        # Renderização de fundo infinito funciona em todos os padrões e temas
        for bg in ("plain", "dots", "lines", "grid"):
            self.view.set_background(bg)
            for tname in (theme.LIGHT, theme.DARK):
                self.view.apply_theme(theme.palette(tname))
                self.assertFalse(self.view.grab().isNull())


class PanAndHandToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.view = DrawingView(use_opengl=False, autosave_ms=20, settings=self.settings)
        self.view.resize(960, 720)
        self.view.apply_theme(theme.palette(theme.LIGHT))
        self.view.show()
        self._app.processEvents()

    def tearDown(self) -> None:
        import gc

        self.view.close()
        self.view.deleteLater()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def test_hand_tool_pans_with_stylus_without_drawing(self) -> None:
        path = storage.create_drawing(self.root, "MaoInfinito", mode=MODE_INFINITE)
        self.view.load_file(path)
        c = self.view.canvas
        vp = c.viewport()

        self.view.hand_btn.click()
        self.assertEqual(c.tool, TOOL_HAND)
        self.assertTrue(self.view.hand_btn.isChecked())

        before = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletPress, 400, 300, 0.5))
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletMove, 260, 220, 0.5))
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletRelease, 260, 220, 0.0))
        after = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))

        self.assertEqual(c.stroke_count, 0)
        self.assertGreater(after.x() - before.x(), 100.0)
        self.assertGreater(after.y() - before.y(), 50.0)

    def test_side_button_pan_on_tablet_and_mouse_restores_previous_tool(self) -> None:
        path = storage.create_drawing(self.root, "BotaoLateral", mode=MODE_INFINITE)
        self.view.load_file(path)
        c = self.view.canvas
        vp = c.viewport()

        self.view.pen_btn.click()
        self.assertEqual(c.tool, TOOL_PEN)

        # Arraste com botão lateral direito da caneta faz pan sem desenhar e mantém ferramenta Caneta
        before = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletPress, 300, 300, 0.5, button=Qt.MouseButton.RightButton))
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletMove, 180, 210, 0.5, button=Qt.MouseButton.RightButton))
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletRelease, 180, 210, 0.0, button=Qt.MouseButton.RightButton))
        after = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))

        self.assertEqual(c.stroke_count, 0)
        self.assertEqual(c.tool, TOOL_PEN)
        self.assertGreater(after.x() - before.x(), 90.0)
        self.assertGreater(after.y() - before.y(), 60.0)

        # Arraste com botão direito do mouse também faz pan sem abrir menu de contexto
        c._last_tablet_ts = 0.0
        before_m = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        with patch.object(c, "_show_image_context_menu") as mock_menu:
            p0 = QPointF(300.0, 300.0)
            p1 = QPointF(420.0, 390.0)
            c.mousePressEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonPress, p0, p0,
                    Qt.MouseButton.RightButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier,
                )
            )
            c.mouseMoveEvent(
                QMouseEvent(
                    QEvent.Type.MouseMove, p1, p1,
                    Qt.MouseButton.NoButton, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier,
                )
            )
            c.mouseReleaseEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonRelease, p1, p1,
                    Qt.MouseButton.RightButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                )
            )
            mock_menu.assert_not_called()
        after_m = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        self.assertLess(after_m.x() - before_m.x(), -90.0)
        self.assertLess(after_m.y() - before_m.y(), -60.0)
        self.assertEqual(c.tool, TOOL_PEN)

    def test_infinite_minimap_visibility_toggle_and_navigation(self) -> None:
        # Em caderno paginado: minimapa e botão ficam ocultos
        p_paged = storage.create_drawing(self.root, "PaginadoMapa")
        self.view.load_file(p_paged)
        self.assertFalse(self.view.minimap.isVisible())
        self.assertFalse(self.view.minimap_toggle_btn.isVisible())

        # Em quadro infinito vazio: map_bounds usa área mínima padrão 1600x1200 [-800, -600, 1600, 1200]
        p_inf = storage.create_drawing(self.root, "InfinitoMapa", mode=MODE_INFINITE)
        self.view.load_file(p_inf)
        mm = self.view.minimap
        c = self.view.canvas
        self.assertTrue(mm.isVisible())
        self.assertTrue(self.view.minimap_toggle_btn.isVisible())
        self.assertEqual(mm.map_bounds(), mm.DEFAULT_EMPTY_BOUNDS)
        self.assertEqual((mm.map_bounds().width(), mm.map_bounds().height()), (1600.0, 1200.0))

        # Arrastar para muito fora da borda do minimapa faz clamp dentro de map_bounds e NUNCA altera sceneRect
        sr_before = c.scene().sceneRect()
        bounds_before = mm.map_bounds()
        far_pt = mm.scene_point_for_widget_pos(QPointF(5000.0, -5000.0))
        self.assertEqual(far_pt.x(), bounds_before.right())
        self.assertEqual(far_pt.y(), bounds_before.top())

        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletPress, 2000.0, 2000.0, 0.6))
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletMove, 4000.0, 4000.0, 0.6))
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletRelease, 4000.0, 4000.0, 0.0))
        self.assertEqual(c.scene().sceneRect(), sr_before)
        self.assertEqual(mm.map_bounds(), bounds_before)

        # Desenha dois traços distantes: map_bounds acompanha traços + margem fixa de 500px
        c.begin_stroke(QPointF(-1200.0, -800.0), 0.6)
        c.extend_stroke(QPointF(-1000.0, -700.0), 0.6)
        c.end_stroke()
        c.begin_stroke(QPointF(1400.0, 900.0), 0.6)
        c.extend_stroke(QPointF(1600.0, 1000.0), 0.6)
        c.end_stroke()

        content = c.content_bounding_rect()
        assert content is not None
        expected_bounds = content.adjusted(-500.0, -500.0, 500.0, 500.0)
        self.assertEqual(mm.map_bounds(), expected_bounds)

        for tname in (theme.LIGHT, theme.DARK):
            self.view.apply_theme(theme.palette(tname))
            self.assertFalse(mm.grab().isNull())

        # Durante o pan/arraste pelo minimapa, o QPixmap de conteúdo é reutilizado em cache e sceneRect não muda
        cached_pm_before = mm._content_pixmap
        self.assertIsNotNone(cached_pm_before)
        sr_with_strokes = c.scene().sceneRect()

        target_local = QPointF(24.0, 20.0)
        expected_scene = mm.scene_point_for_widget_pos(target_local)
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletPress, target_local.x(), target_local.y(), 0.6))
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletMove, 60.0, 45.0, 0.6))
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletRelease, target_local.x(), target_local.y(), 0.0))
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletPress, target_local.x(), target_local.y(), 0.6))
        mm.tabletEvent(_tablet_ev(QEvent.Type.TabletRelease, target_local.x(), target_local.y(), 0.0))

        self.assertEqual(c.scene().sceneRect(), sr_with_strokes)
        self.assertEqual(mm.map_bounds(), expected_bounds)
        self.assertIs(mm._content_pixmap, cached_pm_before)

        vp = c.viewport()
        cam_center = c._to_scene(QPointF(vp.width() / 2.0, vp.height() / 2.0))
        self.assertAlmostEqual(cam_center.x(), expected_scene.x(), delta=30.0)
        self.assertAlmostEqual(cam_center.y(), expected_scene.y(), delta=30.0)

        # Zoom interno do minimapa (+ / -) altera apenas o recorte do minimapa, nunca câmera ou sceneRect
        cam_scale_before = c.scale_factor
        mm.zoom_in_btn.click()
        mm.zoom_in_btn.click()
        self.assertEqual(mm.minimap_zoom, 1.5)
        self.assertEqual(c.scale_factor, cam_scale_before)
        self.assertEqual(c.scene().sceneRect(), sr_with_strokes)

        # Quando minimap_zoom > 1.0, o recorte centraliza na posição atual do viewport principal
        c.pan_to_scene_point(QPointF(1000.0, 600.0))
        vb_zoomed = mm.view_bounds()
        self.assertAlmostEqual(vb_zoomed.width(), expected_bounds.width() / 1.5, delta=1.0)
        self.assertAlmostEqual(vb_zoomed.center().x(), 1000.0, delta=30.0)
        self.assertAlmostEqual(vb_zoomed.center().y(), 600.0, delta=30.0)

        # Limites de zoom (0.5x a 3.0x) e estado dos botões
        mm.set_minimap_zoom(5.0)
        self.assertEqual(mm.minimap_zoom, 3.0)
        self.assertFalse(mm.zoom_in_btn.isEnabled())
        mm.set_minimap_zoom(0.1)
        self.assertEqual(mm.minimap_zoom, 0.5)
        self.assertFalse(mm.zoom_out_btn.isEnabled())
        self.assertTrue(mm.zoom_in_btn.isEnabled())
        self.assertEqual(c.scale_factor, cam_scale_before)
        self.assertEqual(c.scene().sceneRect(), sr_with_strokes)

        # Botão de ocultar/mostrar minimapa funciona
        self.view.minimap_toggle_btn.click()
        self.assertFalse(mm.isVisible())
        self.assertTrue(self.view.minimap_toggle_btn.isVisible())
        self.view.minimap_toggle_btn.click()
        self.assertTrue(mm.isVisible())

    def test_infinite_lasso_resize_duplicate_and_paste_no_page_clamp(self) -> None:
        from mdnotes.drawing import TOOL_LASSO

        p_inf = storage.create_drawing(self.root, "InfinitoSemClamp", mode=MODE_INFINITE)
        self.view.load_file(p_inf)
        c = self.view.canvas

        # Desenha traço em coordenadas negativas fora de [0, 1240]
        c.begin_stroke(QPointF(-500.0, -400.0), 0.5)
        c.extend_stroke(QPointF(-400.0, -300.0), 0.5)
        stroke = c.end_stroke()
        assert stroke is not None

        # Seleciona com laço e redimensiona para cima/esquerda (coordenadas ainda mais negativas)
        c.set_tool(TOOL_LASSO)
        c.select_strokes([stroke.id])
        box = c._selection_box
        assert box is not None
        orig = box.rect()
        c._begin_lasso_drag("tl", QPointF(orig.left(), orig.top()))
        c._do_lasso_drag(QPointF(orig.left() - 200.0, orig.top() - 200.0))
        c._end_lasso_drag()

        resized = c.selected_strokes()[0]
        self.assertLess(min(x for x, _y, _p in resized.points), -600.0)
        self.assertLess(min(y for _x, y, _p in resized.points), -500.0)

        # Duplicar mantém coordenadas negativas sem puxar para >= 0
        dups = self.view.duplicate_selected_strokes(offset_x=20.0, offset_y=20.0)
        self.assertEqual(len(dups), 1)
        self.assertLess(min(x for x, _y, _p in dups[0].points), -550.0)
        self.assertLess(min(y for _x, y, _p in dups[0].points), -450.0)

        # Copiar e colar também preserva coordenadas negativas sem clamp
        try:
            self.assertTrue(self.view.copy_selected_strokes())
            self.assertTrue(self.view.paste_from_clipboard())
            pasted = c.selected_strokes()[0]
            self.assertLess(min(x for x, _y, _p in pasted.points), -500.0)
            self.assertLess(min(y for _x, y, _p in pasted.points), -400.0)
        finally:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.clear()

    def test_set_tool_ends_active_stroke_and_tablet_hover_does_not_block_mouse(self) -> None:
        from mdnotes.drawing import TOOL_ERASER

        p_inf = storage.create_drawing(self.root, "ToolSwitchHover", mode=MODE_INFINITE)
        self.view.load_file(p_inf)
        c = self.view.canvas

        # Inicia traço e troca ferramenta no meio do traço
        c.set_tool(TOOL_PEN)
        c.begin_stroke(QPointF(10.0, 10.0), 0.5)
        c.extend_stroke(QPointF(40.0, 40.0), 0.5)
        self.assertIsNotNone(c._current)
        c.set_tool(TOOL_ERASER)
        self.assertIsNone(c._current)
        self.assertFalse(c._mouse_drawing)
        self.assertEqual(c.tool, TOOL_ERASER)

        # Hover da caneta (pressure == 0.0) não deve atualizar _last_tablet_ts nem bloquear o mouse
        c._last_tablet_ts = 0.0
        c.tabletEvent(_tablet_ev(QEvent.Type.TabletMove, 200.0, 200.0, 0.0))
        self.assertEqual(c._last_tablet_ts, 0.0)
        self.assertFalse(c._mouse_blocked())


if __name__ == "__main__":
    unittest.main()
