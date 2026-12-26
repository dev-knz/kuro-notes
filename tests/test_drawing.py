"""Testes do formato .taedraw, do suporte no storage e do canvas/visualização de desenho."""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QColor, QImage, QPointingDevice, QTabletEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mdnotes import storage, theme
from mdnotes.drawing import (
    DRAW_HOLD_DELAY_MS,
    LASER_FADEOUT_DURATION_S,
    LASER_FALLBACK_DARK,
    LASER_FALLBACK_LIGHT,
    LASER_HOLD_MS,
    LASER_TICK_MS,
    TOOL_ERASER,
    TOOL_HAND,
    TOOL_INSERT_SPACE,
    TOOL_LASER,
    TOOL_LASSO,
    TOOL_PEN,
    TOOL_SELECT,
    Z_HIGHLIGHTER,
    Z_IMAGE,
    Z_LASER,
    Z_PEN,
    DrawingCanvas,
    LaserDotItem,
    LaserSegmentItem,
    StrokeItem,
)
from mdnotes.drawing.view import COLOR_PALETTE_KEY, PEN_SETTINGS_KEY, DrawingView
from mdnotes.drawing_model import (
    PAGE_WIDTH,
    DrawingFormatError,
    DrawingImage,
    PenSettings,
    Stroke,
    apply_pressure_curve,
    dumps_document,
    ema_step,
    gamma_from_curve,
    loads_document,
    resolve_color,
    segment_width_for_pressure,
    smooth_stroke_points,
)
from mdnotes.shape_recognition import EllipseShape, LineShape, PolygonShape, is_scribble_erase, recognize_shape
from mdnotes.sidebar import PATH_ROLE, Sidebar


class DrawingModelAndStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_roundtrip_serialization(self) -> None:
        stroke = Stroke("abc", "blue", 3.4, False, [(1.0, 2.0, 0.5), (3.126, 4.0, 1.0)])
        text = dumps_document([stroke], "lines")
        doc = loads_document(text)
        self.assertEqual(doc.background, "lines")
        self.assertEqual(len(doc.strokes), 1)
        got = doc.strokes[0]
        self.assertEqual((got.id, got.color, got.width, got.highlighter), ("abc", "blue", 3.4, False))
        self.assertEqual(got.points[1], (3.13, 4.0, 1.0))
        raw = stroke.to_dict()
        self.assertEqual(set(raw), {"id", "cor", "espessura_base", "is_highlighter", "pontos"})

    def test_invalid_documents(self) -> None:
        self.assertEqual(loads_document("").strokes, [])
        with self.assertRaises(DrawingFormatError):
            loads_document("{nao json")
        with self.assertRaises(DrawingFormatError):
            loads_document('{"formato": "outro"}')
        bad = '{"formato":"taedraw","tracos":[{"id":"x","espessura_base":2,"pontos":[[1,2]]}]}'
        with self.assertRaises(DrawingFormatError):
            loads_document(bad)

    def test_color_resolution_adapts_to_theme(self) -> None:
        self.assertNotEqual(resolve_color("ink", False), resolve_color("ink", True))
        self.assertEqual(resolve_color("#112233", True), "#112233")
        self.assertEqual(resolve_color("lixo", False), resolve_color("ink", False))

    def test_create_list_rename_move_drawing(self) -> None:
        d1 = storage.create_drawing(self.root)
        d2 = storage.create_drawing(self.root)
        note = storage.create_note(self.root, "Nota")
        self.assertEqual(d1.suffix, ".taedraw")
        self.assertNotEqual(d1, d2)
        self.assertEqual(loads_document(storage.read_note(d1)).strokes, [])

        listed = storage.list_notes(self.root)
        self.assertIn(d1, listed)
        self.assertIn(note, listed)

        renamed = storage.rename_note(d1, "Esboço.taedraw")
        self.assertEqual(renamed.name, "Esboço.taedraw")
        with self.assertRaises(storage.NoteError) as ctx:
            storage.rename_note(d2, "Esboço")
        from mdnotes import i18n

        self.assertIn(i18n.tr("storage.kind.drawing"), str(ctx.exception))

        sub = storage.create_subfolder(self.root, "Sub")
        moved = storage.move_item(renamed, sub)
        self.assertEqual(moved.parent, sub)

    def test_search_matches_drawing_by_name_only(self) -> None:
        d = storage.create_drawing(self.root, "Planta baixa")
        storage.clear_search_cache()
        self.assertIn(d, storage.search_notes(self.root, "planta"))
        self.assertNotIn(d, storage.search_notes(self.root, "formato"))

    def test_pen_settings_clamping_and_json_roundtrip(self) -> None:
        pen = PenSettings(
            espessura=5.4,
            sensibilidade_pressao=40,
            curva_gamma=-25,
            suavizacao=65,
            ajuste_formas=False,
            riscar_apagar=False,
            botao_borracha=True,
        )
        raw = json.loads(pen.to_json())
        self.assertEqual(
            set(raw),
            {
                "espessura",
                "sensibilidade_pressao",
                "curva_gamma",
                "suavizacao",
                "ajuste_formas",
                "riscar_apagar",
                "botao_borracha",
            },
        )
        self.assertEqual(PenSettings.from_json(pen.to_json()), pen)
        self.assertFalse(PenSettings().botao_borracha)

        # Limites fora da faixa e JSON corrompido são normalizados com segurança
        clamped = PenSettings(espessura=99.0, sensibilidade_pressao=200, curva_gamma=-99, suavizacao=-10).clamped()
        self.assertEqual(clamped, PenSettings(espessura=12.0, sensibilidade_pressao=100, curva_gamma=-50, suavizacao=0))
        self.assertEqual(PenSettings.from_json("{invalido"), PenSettings())

    def test_pressure_curve_sensitivity_and_gamma(self) -> None:
        # Sensibilidade 0% -> monoline (espessura uniforme para qualquer pressão)
        for p in (0.0, 0.25, 0.5, 1.0):
            eff = apply_pressure_curve(p, sensitivity=0, curva_gamma=25)
            self.assertAlmostEqual(eff, 1.0, places=6)
            self.assertAlmostEqual(segment_width_for_pressure(4.0, eff), 4.0, places=6)

        # Sensibilidade 100% -> variação expressiva entre leve e forte
        low = apply_pressure_curve(0.1, sensitivity=100, curva_gamma=0)
        high = apply_pressure_curve(1.0, sensitivity=100, curva_gamma=0)
        self.assertLess(segment_width_for_pressure(4.0, low), segment_width_for_pressure(4.0, high) * 0.4)

        # Curva gamma: -50 (macia) engrossa mais rápido; +50 (firme) exige mais força
        self.assertLess(gamma_from_curve(-50), 1.0)
        self.assertAlmostEqual(gamma_from_curve(0), 1.0, places=6)
        self.assertGreater(gamma_from_curve(50), 1.0)
        soft = apply_pressure_curve(0.4, sensitivity=100, curva_gamma=-50)
        neutral = apply_pressure_curve(0.4, sensitivity=100, curva_gamma=0)
        firm = apply_pressure_curve(0.4, sensitivity=100, curva_gamma=50)
        self.assertGreater(soft, neutral)
        self.assertGreater(neutral, firm)

    def test_soft_pressure_curve_light_touch_and_floor(self) -> None:
        base_w = 4.0
        # Curva Macia (-50) com sensibilidade padrão (75%): toque leve (0.01 e 0.05) entrega ~80-90% da espessura
        for p in (0.01, 0.05):
            eff = apply_pressure_curve(p, sensitivity=75, curva_gamma=-50)
            ratio = segment_width_for_pressure(base_w, eff) / base_w
            self.assertGreaterEqual(ratio, 0.80)
            self.assertLessEqual(ratio, 0.92)

        # Mesmo em sensibilidade 100% e toque mínimo > 0, largura respeita piso elevado (~0.45-0.55+)
        eff_tiny = apply_pressure_curve(1e-4, sensitivity=100, curva_gamma=-50)
        self.assertGreaterEqual(segment_width_for_pressure(base_w, eff_tiny) / base_w, 0.45)
        eff_05 = apply_pressure_curve(0.05, sensitivity=100, curva_gamma=-50)
        ratio_05 = segment_width_for_pressure(base_w, eff_05) / base_w
        self.assertGreaterEqual(ratio_05, 0.80)
        self.assertLessEqual(ratio_05, 0.90)

        # Curvas Neutra (0), Firme (> 0) e monoline (sens=0) permanecem intactas
        self.assertAlmostEqual(apply_pressure_curve(0.05, sensitivity=100, curva_gamma=0), 0.05, places=6)
        self.assertAlmostEqual(
            apply_pressure_curve(0.05, sensitivity=100, curva_gamma=50),
            0.05 ** (2.0 ** 1.5),
            places=6,
        )
        self.assertAlmostEqual(apply_pressure_curve(0.01, sensitivity=0, curva_gamma=-50), 1.0, places=6)

    def test_ema_and_chaikin_smoothing_reduce_tremor(self) -> None:
        self.assertEqual(ema_step(10.0, 20.0, 50.0, 80.0, smoothing=0), (50.0, 80.0))
        ex, ey = ema_step(10.0, 20.0, 50.0, 80.0, smoothing=100)
        self.assertGreater(ex, 10.0)
        self.assertLess(ex, 25.0)
        self.assertGreater(ey, 20.0)
        self.assertLess(ey, 40.0)

        # Linha horizontal (y=100) com tremor vertical interno (±8 px)
        noisy = [
            (float(i * 10), 100.0 if i in (0, 14) else 100.0 + (8.0 if i % 2 else -8.0), 0.7)
            for i in range(15)
        ]
        self.assertEqual(smooth_stroke_points(noisy, smoothing=0), noisy)

        med = smooth_stroke_points(noisy, smoothing=45)
        strong = smooth_stroke_points(noisy, smoothing=95)
        # Extremidades preservadas exatamente
        self.assertEqual(med[0], noisy[0])
        self.assertEqual(med[-1], noisy[-1])
        self.assertEqual(strong[0], noisy[0])
        self.assertEqual(strong[-1], noisy[-1])

        def _tremor(pts: list[tuple[float, float, float]]) -> float:
            inner = pts[1:-1]
            return sum(abs(y - 100.0) for _x, y, _p in inner) / max(1, len(inner))

        self.assertLess(_tremor(med), _tremor(noisy))
        self.assertLess(_tremor(strong), _tremor(med))

    def test_drawing_image_roundtrip_asset_migration_and_orphan_clean(self) -> None:
        img = DrawingImage("img1", "assets/img-teste.png", 42.5, 80.0, 320.0, 180.0)
        text = dumps_document([], "dots", images=[img])
        doc = loads_document(text)
        self.assertEqual(len(doc.images), 1)
        self.assertEqual(doc.images[0], img)

        # Salvar imagem em assets/ e referenciar num .taedraw
        drawing_path = storage.create_drawing(self.root, "ComImagem")
        rel = storage.save_image_bytes(self.root, b"\x89PNG\r\n\x1a\nfake", ext="png")
        orphan_rel = storage.save_image_bytes(self.root, b"\x89PNG\r\n\x1a\norphan", ext="png")
        storage.write_note(
            drawing_path,
            dumps_document([], "dots", images=[DrawingImage("i1", rel, 10.0, 20.0, 200.0, 100.0)]),
        )

        # Limpeza de imagens órfãs preserva a usada pelo .taedraw e remove apenas a órfã
        removed = storage.clean_orphan_assets(self.root)
        self.assertEqual([p.name for p in removed], [Path(orphan_rel).name])
        self.assertTrue((self.root / rel).is_file())

        # Mover o .taedraw para subpasta migra a imagem de assets/ junto
        sub = storage.create_subfolder(self.root, "PastaDestino")
        moved = storage.move_item(drawing_path, sub)
        self.assertEqual(moved.parent, sub)
        self.assertTrue((sub / rel).is_file())
        self.assertFalse((self.root / rel).exists())


class SidebarDrawingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_new_drawing_button_and_tree_item(self) -> None:
        import gc

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            drawing = storage.create_drawing(root, "Rabisco")
            sidebar = Sidebar()
            sidebar.apply_theme(theme.palette(theme.LIGHT), False)
            sidebar.set_folder(root)
            sidebar.set_notes(storage.list_notes(root), None)

            emitted: list[Path] = []
            sidebar.newDrawingRequested.connect(emitted.append)
            sidebar.new_btn.click()
            self._app.processEvents()
            self.assertTrue(sidebar.new_menu.isVisible())
            self.assertEqual(sidebar.new_drawing_action.text(), "New drawing")
            sidebar.new_drawing_action.trigger()
            sidebar.new_menu.close()
            self.assertEqual(emitted, [root])

            item = sidebar.tree.invisibleRootItem().child(0)
            self.assertEqual(Path(item.data(0, PATH_ROLE)), drawing)
            self.assertFalse(item.icon(0).isNull())

            sidebar.close()
            sidebar.deleteLater()
            self._app.processEvents()
            gc.collect()


_ERASER_DEVICE: QPointingDevice | None = None


def _tablet_event(kind, x: float, y: float, pressure: float, button=None, pointer=None) -> QTabletEvent:
    global _ERASER_DEVICE
    pressed = kind != QEvent.Type.TabletRelease
    if button is None:
        btn = Qt.MouseButton.LeftButton if pressed else Qt.MouseButton.NoButton
    else:
        btn = button if pressed else Qt.MouseButton.NoButton
    if pointer == QPointingDevice.PointerType.Eraser:
        if _ERASER_DEVICE is None:
            _ERASER_DEVICE = QPointingDevice(
                "eraser",
                2,
                QPointingDevice.DeviceType.Stylus,
                QPointingDevice.PointerType.Eraser,
                QPointingDevice.Capability.Position | QPointingDevice.Capability.Pressure,
                1,
                3,
            )
        dev = _ERASER_DEVICE
    else:
        dev = QPointingDevice.primaryPointingDevice()
    pos = QPointF(x, y)
    return QTabletEvent(
        kind, dev, pos, pos, pressure,
        0.0, 0.0, 0.0, 0.0, 0.0, Qt.KeyboardModifier.NoModifier, btn, btn,
    )


class DrawingCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.canvas = DrawingCanvas(use_opengl=False)
        self.canvas.resize(900, 700)
        self.canvas.show()
        self.canvas.reset_view()
        self._app.processEvents()
        self.added: list = []
        self.erased: list = []
        self.canvas.strokeAdded.connect(self.added.append)
        self.canvas.strokesErased.connect(self.erased.append)

    def tearDown(self) -> None:
        import gc

        self.canvas.close()
        self.canvas.deleteLater()
        self._app.processEvents()
        gc.collect()

    def _draw_with_pen(self, x0: float, y0: float, n: int = 8, step: float = 12.0) -> None:
        c = self.canvas
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, x0, y0, 0.2))
        for i in range(1, n + 1):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, x0 + i * step, y0 + i * 3, 0.2 + i * 0.1))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, x0 + n * step, y0 + n * 3, 0.0))

    def test_pen_records_pressure_and_flags(self) -> None:
        self.assertFalse(self.canvas.is_tablet_active)
        self._draw_with_pen(100, 100)
        self.assertFalse(self.canvas.is_tablet_active)
        self.assertEqual(len(self.added), 1)
        stroke = self.added[0]
        pressures = [p for _x, _y, p in stroke.points]
        self.assertEqual(pressures[0], pressures[0])
        self.assertGreater(max(pressures), min(pressures))
        item = self.canvas._items[stroke.id]
        self.assertLess(item.segment_width(0.1), item.segment_width(1.0))
        self.assertEqual(self.canvas.stroke_count, 1)

    def test_mouse_ignored_while_tablet_active_but_works_as_fallback(self) -> None:
        c = self.canvas
        vp = c.viewport()
        # Caneta em contato: mouse "fantasma" não pode gerar traço duplicado.
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 100, 100, 0.5))
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=QPoint(300, 300))
        QTest.mouseMove(vp, QPoint(340, 320))
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=QPoint(340, 320))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 140, 120, 0.5))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 140, 120, 0.0))
        self.assertEqual(len(self.added), 1)

        # Sem caneta ativa (após a janela de guarda), o mouse funciona como fallback.
        c._last_tablet_ts = 0.0
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, pos=QPoint(300, 300))
        QTest.mouseMove(vp, QPoint(340, 320))
        QTest.mouseMove(vp, QPoint(380, 340))
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=QPoint(380, 340))
        self.assertEqual(len(self.added), 2)

    def test_stroke_eraser_removes_whole_stroke(self) -> None:
        c = self.canvas
        self._draw_with_pen(100, 100, n=10)
        self._draw_with_pen(100, 400, n=10)
        self.assertEqual(c.stroke_count, 2)
        c.set_tool(TOOL_ERASER)
        c._last_tablet_ts = 0.0
        # Clique sobre o primeiro traço apaga o objeto inteiro.
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 160, 118, 0.5))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 160, 118, 0.0))
        self.assertEqual(c.stroke_count, 1)
        self.assertEqual(len(self.erased), 1)
        self.assertEqual(len(self.erased[0]), 1)
        self.assertEqual(len(self.added), 2)

    def test_pan_zoom_and_theme(self) -> None:
        c = self.canvas
        before = c.scale_factor
        c.zoom_by(1.5)
        self.assertAlmostEqual(c.scale_factor, before * 1.5, places=3)
        c.zoom_by(1000.0)
        self.assertLessEqual(c.scale_factor, 6.0 + 1e-9)
        c.zoom_by(1e-6)
        self.assertGreaterEqual(c.scale_factor, 0.25 - 1e-9)

        # Pan por botão do meio
        c.reset_view()
        c.zoom_by(2.0)
        hbar = c.horizontalScrollBar()
        start = hbar.value()
        vp = c.viewport()
        c._last_tablet_ts = 0.0
        QTest.mousePress(vp, Qt.MouseButton.MiddleButton, pos=QPoint(400, 300))
        QTest.mouseMove(vp, QPoint(360, 300))
        QTest.mouseRelease(vp, Qt.MouseButton.MiddleButton, pos=QPoint(360, 300))
        self.assertNotEqual(hbar.value(), start)
        self.assertEqual(c.stroke_count, 0)

        # Renderização em temas claro/escuro e com todos os fundos
        from mdnotes import theme

        self._draw_with_pen(100, 100)
        for name in (theme.LIGHT, theme.DARK):
            c.set_theme(theme.palette(name))
            for bg in ("plain", "dots", "lines"):
                c.set_background(bg)
                self.assertFalse(c.grab().isNull())
        self.assertEqual(c._paper, "#1e2128")
        self.assertTrue(all(isinstance(i, StrokeItem) for i in c._items.values()))

    def test_canvas_pressure_sensitivity_and_gamma(self) -> None:
        c = self.canvas
        # Sensibilidade 0% -> traço monoline (pressão efetiva constante = 1.0)
        c.set_pen_settings(PenSettings(espessura=4.0, sensibilidade_pressao=0, curva_gamma=0, suavizacao=0))
        self._draw_with_pen(100, 120, n=6)
        monoline = self.added[-1]
        self.assertTrue(all(abs(p - 1.0) < 1e-6 for _x, _y, p in monoline.points))

        # Curva macia (-50) vs firme (+50) na mesma pressão intermediária (0.4)
        def _draw_const_pressure(y0: float, curve: int) -> Stroke:
            c.set_pen_settings(PenSettings(espessura=4.0, sensibilidade_pressao=100, curva_gamma=curve, suavizacao=0))
            c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 100, y0, 0.4))
            for i in range(1, 6):
                c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 100 + i * 16, y0, 0.4))
            c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 180, y0, 0.0))
            return self.added[-1]

        soft_stroke = _draw_const_pressure(220, -50)
        firm_stroke = _draw_const_pressure(280, 50)
        soft_item = c._items[soft_stroke.id]
        firm_item = c._items[firm_stroke.id]
        self.assertGreater(soft_stroke.points[2][2], firm_stroke.points[2][2])
        self.assertGreater(
            soft_item.segment_width(soft_stroke.points[2][2]),
            firm_item.segment_width(firm_stroke.points[2][2]),
        )

    def test_tablet_light_contact_starts_immediately_and_hover_never_draws(self) -> None:
        c = self.canvas
        c.set_pen_settings(PenSettings(espessura=4.0, sensibilidade_pressao=75, curva_gamma=-50, suavizacao=0))
        before = len(self.added)

        # 1. Hover no ar (TabletMove com pressure == 0.0 e sem botão) NUNCA dispara traço
        for i in range(6):
            c.tabletEvent(
                _tablet_event(
                    QEvent.Type.TabletMove,
                    120.0 + i * 15.0,
                    140.0 + i * 5.0,
                    0.0,
                    button=Qt.MouseButton.NoButton,
                )
            )
        self.assertFalse(c.is_tablet_active)
        self.assertFalse(c.has_active_stroke)
        self.assertEqual(len(self.added), before)

        # 2. Contato físico baixíssimo (pressure = 0.005) em TabletMove inicia imediatamente
        #    e preserva micro-movimentos iniciais (< MIN_POINT_DISTANCE) sem descartar o início
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 140.0, 180.0, 0.005, button=Qt.MouseButton.NoButton))
        self.assertTrue(c.is_tablet_active)
        self.assertTrue(c.has_active_stroke)
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 140.3, 180.2, 0.01, button=Qt.MouseButton.NoButton))
        self.assertIsNotNone(c._current)
        assert c._current is not None
        self.assertGreaterEqual(len(c._current.stroke.points), 2)
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 156.0, 184.0, 0.05, button=Qt.MouseButton.NoButton))
        # Levantar a caneta (pressure = 0.0 sem clique) encerra o traço iniciado por pressão leve
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 158.0, 184.0, 0.0, button=Qt.MouseButton.NoButton))
        self.assertFalse(c.is_tablet_active)
        self.assertFalse(c.has_active_stroke)
        self.assertEqual(len(self.added), before + 1)

        light_stroke = self.added[-1]
        light_item = c._items[light_stroke.id]
        self.assertGreaterEqual(len(light_stroke.points), 3)
        for _x, _y, eff_p in light_stroke.points:
            ratio = light_item.segment_width(eff_p) / light_stroke.width
            self.assertGreaterEqual(ratio, 0.78)

        # 3. Transição contínua: contato leve via TabletMove seguido de TabletPress e TabletRelease
        #    gera exatamente 1 traço sem perder o ponto inicial
        before_handoff = len(self.added)
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 200.0, 240.0, 0.01, button=Qt.MouseButton.NoButton))
        self.assertTrue(c.has_active_stroke)
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 200.3, 240.2, 0.05))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 230.0, 246.0, 0.15))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 230.0, 246.0, 0.0))
        self.assertFalse(c.is_tablet_active)
        self.assertFalse(c.has_active_stroke)
        self.assertEqual(len(self.added), before_handoff + 1)
        self.assertGreaterEqual(len(self.added[-1].points), 3)

    def test_canvas_ema_and_chaikin_stabilization(self) -> None:
        c = self.canvas

        def _draw_jittery(y_center: float, smoothing: int) -> Stroke:
            c.set_pen_settings(PenSettings(espessura=3.4, sensibilidade_pressao=75, curva_gamma=0, suavizacao=smoothing))
            c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 100, y_center, 0.6))
            for i in range(1, 14):
                dy = 12.0 if i % 2 else -12.0
                c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 100 + i * 14, y_center + dy, 0.6))
            c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 100 + 14 * 14, y_center, 0.0))
            return self.added[-1]

        raw_stroke = _draw_jittery(180.0, smoothing=0)
        smooth_stroke = _draw_jittery(320.0, smoothing=90)

        def _vertical_spread(stroke: Stroke) -> float:
            ys = [y for _x, y, _p in stroke.points]
            return max(ys) - min(ys)

        self.assertLess(_vertical_spread(smooth_stroke), _vertical_spread(raw_stroke))
        # QPainterPath final consolidado no StrokeItem não está vazio
        self.assertFalse(c._items[smooth_stroke.id]._poly.isEmpty())

    def test_draw_and_hold_line_snap_and_interactive_drag(self) -> None:
        c = self.canvas
        self.assertEqual(c._hold_timer.interval(), DRAW_HOLD_DELAY_MS)
        self.assertTrue(c._hold_timer.isSingleShot())

        # Usa intervalo reduzido para testar o QTimer real rapidamente
        c._hold_timer.setInterval(40)
        snapped_kinds: list[str] = []
        c.shapeSnapped.connect(snapped_kinds.append)

        # Desenha uma linha levemente trêmula e mantém a ponta parada
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 120, 200, 0.7))
        for i in range(1, 16):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 120 + i * 12, 200 + (2.0 if i % 2 else -2.0), 0.7))
        # Micro-tremor dentro do limiar (<= 3px) não deve cancelar a espera
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 301.0, 201.0, 0.7))
        QTest.qWait(90)
        self.assertTrue(c.is_shape_snapped)
        self.assertEqual(snapped_kinds, ["line"])
        self.assertEqual(c.viewport().cursor().shape(), Qt.CursorShape.SizeAllCursor)

        # Continua segurando e arrasta próximo de 45° -> imã angular trava em 45° mantendo início ancorado
        start_pt = c._current.stroke.points[0]
        target_vp = QPointF(120 + 140, 200 + 135)  # ~43.9° -> imã puxa para 45° exato
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, target_vp.x(), target_vp.y(), 0.7))
        dragged_pts = c._current.stroke.points
        self.assertEqual(len(dragged_pts), 2)
        self.assertAlmostEqual(dragged_pts[0][0], start_pt[0], places=3)
        self.assertAlmostEqual(dragged_pts[0][1], start_pt[1], places=3)
        dx = dragged_pts[1][0] - dragged_pts[0][0]
        dy = dragged_pts[1][1] - dragged_pts[0][1]
        self.assertAlmostEqual(math.degrees(math.atan2(dy, dx)), 45.0, delta=0.5)

        # Solta a caneta: consolida a reta e restaura o cursor
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, target_vp.x(), target_vp.y(), 0.0))
        self.assertFalse(c.is_shape_snapped)
        self.assertEqual(c.viewport().cursor().shape(), Qt.CursorShape.CrossCursor)
        self.assertEqual(len(self.added), 1)
        self.assertEqual(len(self.added[0].points), 2)

    def test_draw_and_hold_closed_shape_and_disable_flag(self) -> None:
        c = self.canvas
        c._hold_timer.setInterval(40)
        snapped: list[str] = []
        c.shapeSnapped.connect(snapped.append)

        # Desenha um círculo à mão livre e segura
        cx, cy, r = 340.0, 260.0, 70.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, cx + r, cy, 0.7))
        for i in range(1, 36):
            a = 2.0 * math.pi * i / 36
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, cx + r * math.cos(a), cy + r * math.sin(a), 0.7))
        QTest.qWait(90)
        self.assertEqual(snapped, ["circle"])
        before_w = c._current.boundingRect().width()

        # Arrasta para fora enquanto segura -> redimensiona o círculo ao redor do centro
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, cx + r * 1.6, cy, 0.7))
        after_w = c._current.boundingRect().width()
        self.assertGreater(after_w, before_w * 1.3)
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, cx + r * 1.6, cy, 0.0))
        self.assertEqual(len(self.added), 1)

        # Com ajuste_formas desativado, segurar não dispara Shape Snap
        c.set_pen_settings(PenSettings(ajuste_formas=False))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 120, 420, 0.7))
        for i in range(1, 14):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 120 + i * 12, 420, 0.7))
        QTest.qWait(90)
        self.assertFalse(c.is_shape_snapped)
        self.assertEqual(len(snapped), 1)
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 288, 420, 0.0))

    def test_highlighter_zvalue_below_pen_on_draw_and_load(self) -> None:
        c = self.canvas
        c.set_pen(3.4, False)
        self._draw_with_pen(120, 140, n=6)
        pen_stroke = self.added[-1]

        # Marca-texto desenhado DEPOIS da caneta ainda deve ficar em camada inferior
        c.set_pen(16.0, True)
        self._draw_with_pen(120, 140, n=6)
        hl_stroke = self.added[-1]

        self.assertEqual(c._items[hl_stroke.id].zValue(), Z_HIGHLIGHTER)
        self.assertEqual(c._items[pen_stroke.id].zValue(), Z_PEN)
        self.assertLess(c._items[hl_stroke.id].zValue(), c._items[pen_stroke.id].zValue())

        # Recarregar de .taedraw preserva exatamente a ordenação zValue
        doc = loads_document(dumps_document([pen_stroke, hl_stroke]))
        c.load(doc.strokes, doc.background)
        self.assertEqual(c._items[hl_stroke.id].zValue(), Z_HIGHLIGHTER)
        self.assertEqual(c._items[pen_stroke.id].zValue(), Z_PEN)

    def test_tablet_side_button_temporary_eraser(self) -> None:
        c = self.canvas
        self._draw_with_pen(100, 160, n=10)
        self._draw_with_pen(100, 320, n=10)
        self.assertEqual(c.stroke_count, 2)
        self.assertEqual(c.tool, TOOL_PEN)
        self.assertFalse(c.pen_settings.botao_borracha)

        # Por padrão (botao_borracha=False), botão lateral NÃO apaga traços acidentalmente
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 160, 178, 0.5, button=Qt.MouseButton.RightButton))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 170, 180, 0.5, button=Qt.MouseButton.RightButton))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 170, 180, 0.0, button=Qt.MouseButton.RightButton))
        self.assertEqual(len(self.erased), 0)
        self.assertGreaterEqual(c.stroke_count, 2)

        # Remove o traço extra desenhado acima para manter apenas os 2 originais
        while c.stroke_count > 2:
            c.remove_stroke(c.strokes()[-1].id)

        # Ao habilitar botao_borracha=True, botão lateral (RightButton / MiddleButton) apaga temporariamente
        c.set_pen_settings(PenSettings(botao_borracha=True))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 160, 178, 0.5, button=Qt.MouseButton.RightButton))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 170, 180, 0.5, button=Qt.MouseButton.RightButton))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 170, 180, 0.0, button=Qt.MouseButton.RightButton))
        self.assertEqual(c.stroke_count, 1)
        self.assertEqual(len(self.erased), 1)
        self.assertEqual(c.tool, TOOL_PEN)

        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 160, 338, 0.5, button=Qt.MouseButton.MiddleButton))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 160, 338, 0.0, button=Qt.MouseButton.MiddleButton))
        self.assertEqual(c.stroke_count, 0)
        self.assertEqual(c.tool, TOOL_PEN)

        # Ao soltar o botão lateral, o próximo traço normal volta a desenhar com a caneta
        self._draw_with_pen(100, 200, n=6)
        self.assertEqual(c.stroke_count, 1)

        # Ponta borracha física (PointerType.Eraser) continua funcionando mesmo com botao_borracha=False
        c.set_pen_settings(PenSettings(botao_borracha=False))
        c.tabletEvent(
            _tablet_event(
                QEvent.Type.TabletPress,
                130,
                210,
                0.5,
                pointer=QPointingDevice.PointerType.Eraser,
            )
        )
        c.tabletEvent(
            _tablet_event(
                QEvent.Type.TabletRelease,
                130,
                210,
                0.0,
                pointer=QPointingDevice.PointerType.Eraser,
            )
        )
        self.assertEqual(c.stroke_count, 0)

    def test_scribble_to_erase_removes_pen_and_highlighter_atomically(self) -> None:
        c = self.canvas
        c.set_pen_settings(PenSettings(espessura=3.4, sensibilidade_pressao=75, curva_gamma=0, suavizacao=0, riscar_apagar=True))
        # Desenha um traço de caneta e um de marca-texto na mesma área
        c.set_pen(3.4, False)
        self._draw_with_pen(150, 200, n=8)
        c.set_pen(16.0, True)
        self._draw_with_pen(150, 212, n=8)
        c.set_pen(3.4, False)
        self.assertEqual(c.stroke_count, 2)
        added_before = len(self.added)

        # Faz um zigue-zague rápido sobre ambos os traços
        zig = [(145, 195), (245, 200), (150, 212), (242, 216), (148, 228), (240, 232)]
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, zig[0][0], zig[0][1], 0.7))
        for a, b in zip(zig, zig[1:]):
            for s in range(1, 5):
                t = s / 4.0
                c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), 0.7))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, zig[-1][0], zig[-1][1], 0.0))

        # Os dois traços devem ter sido apagados em um único evento e o rabisco não deve ter sido salvo
        self.assertEqual(c.stroke_count, 0)
        self.assertEqual(len(self.added), added_before)
        self.assertEqual(len(self.erased), 1)
        self.assertEqual(len(self.erased[0]), 2)

    def test_stroke_rendering_batching_cache_and_viewport_mode(self) -> None:
        from PySide6.QtWidgets import QGraphicsItem, QGraphicsView

        # Padrão usa Raster + repintura parcial + cache de fundo (sem stall de FullViewportUpdate)
        default_canvas = DrawingCanvas()
        try:
            self.assertFalse(default_canvas.uses_opengl)
            self.assertEqual(default_canvas.viewportUpdateMode(), QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate)
            self.assertEqual(default_canvas.cacheMode(), QGraphicsView.CacheMode.CacheBackground)
        finally:
            default_canvas.close()
            default_canvas.deleteLater()
            self._app.processEvents()

        c = self.canvas
        # Traço monoline (sensibilidade 0%) consolida em 1 único balde de QPainterPath
        c.set_pen_settings(PenSettings(espessura=3.4, sensibilidade_pressao=0, curva_gamma=0, suavizacao=0))
        self._draw_with_pen(100, 120, n=24)
        mono_item = c._items[self.added[-1].id]
        self.assertEqual(len(mono_item._width_buckets), 1)
        self.assertEqual(mono_item.cacheMode(), QGraphicsItem.CacheMode.DeviceCoordinateCache)

        # Traço com pressão variável agrupa 40 segmentos em poucos baldes quantizados e renderiza sem erro
        c.set_pen_settings(PenSettings(espessura=4.0, sensibilidade_pressao=100, curva_gamma=0, suavizacao=0))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 80, 220, 0.15))
        for i in range(1, 41):
            p = 0.15 + 0.85 * (i / 40.0)
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 80 + i * 8, 220 + 12 * math.sin(i * 0.3), p))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 400, 220, 0.0))

        var_item = c._items[self.added[-1].id]
        self.assertGreater(len(var_item._width_buckets), 1)
        self.assertLessEqual(len(var_item._width_buckets), 16)
        self.assertEqual(var_item.cacheMode(), QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.assertFalse(c.grab().isNull())

        # Trocar tema atualiza cor das canetas em cache nos baldes
        light_hex = var_item._qcolor.name()
        c.set_theme(theme.palette(theme.DARK))
        dark_hex = var_item._qcolor.name()
        self.assertNotEqual(light_hex, dark_hex)
        for pen, _path in var_item._width_buckets.values():
            self.assertEqual(pen.color().name(), dark_hex)

    def test_laser_pointer_trail_dot_fadeout_and_scene_cleanup(self) -> None:
        c = self.canvas
        c.set_tool(TOOL_LASER)
        self.assertEqual(c.tool, TOOL_LASER)
        self.assertEqual(c._laser_timer.interval(), LASER_TICK_MS)
        self.assertEqual(c._laser_hold_timer.interval(), LASER_HOLD_MS)
        self.assertEqual(LASER_HOLD_MS, 900)
        self.assertAlmostEqual(LASER_FADEOUT_DURATION_S, 0.25, places=2)

        # Com cor padrão "ink", usa ciano de alto contraste adaptado ao tema claro/escuro
        self.assertEqual(c._laser_color().name().lower(), LASER_FALLBACK_LIGHT)
        c.set_theme(theme.palette(theme.DARK))
        self.assertEqual(c._laser_color().name().lower(), LASER_FALLBACK_DARK)
        c.set_theme(theme.palette(theme.LIGHT))

        # Selecionar cor na paleta reflete na cor do laser
        c.set_color("orange")
        self.assertNotEqual(c._laser_color().name().lower(), LASER_FALLBACK_LIGHT)

        # Movimento com caneta (tabletEvent): cria traço contínuo sem ponto/círculo extra na ponta
        c._last_tablet_ts = 0.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 120, 140, 0.7))
        self.assertFalse(c.has_laser_dot)
        self.assertFalse(c._laser_hold_timer.isActive())
        self.assertFalse(c._laser_timer.isActive())
        for i in range(1, 10):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 120 + i * 18, 140 + i * 8, 0.7))
        self.assertEqual(c.laser_segment_count, 1)
        self.assertEqual(c.stroke_count, 0)
        self.assertEqual(self.added, [])

        # Enquanto a caneta permanece pressionada, os traços permanecem com opacidade total (1.0)
        QTest.qWait(150)
        self.assertTrue(all(seg.opacity() == 1.0 for seg in c._laser_segments))
        self.assertFalse(c._laser_hold_timer.isActive())

        scene_items = c.scene().items()
        dots = [it for it in scene_items if isinstance(it, LaserDotItem)]
        segs = [it for it in scene_items if isinstance(it, LaserSegmentItem)]
        self.assertEqual(len(dots), 0)
        self.assertEqual(len(segs), 1)
        self.assertGreater(Z_LASER, Z_PEN)
        self.assertEqual(segs[0].zValue(), Z_LASER)

        # Verifica as 2 camadas limpas (halo ~10px ~20% + núcleo ~2.5px ~90%) com pontas/junções arredondadas
        self.assertEqual(len(segs[0]._pens), 2)
        halo_pen, core_pen = segs[0]._pens
        self.assertEqual(halo_pen.capStyle(), Qt.PenCapStyle.RoundCap)
        self.assertEqual(halo_pen.joinStyle(), Qt.PenJoinStyle.RoundJoin)
        self.assertEqual(core_pen.capStyle(), Qt.PenCapStyle.RoundCap)
        self.assertEqual(core_pen.joinStyle(), Qt.PenJoinStyle.RoundJoin)
        self.assertAlmostEqual(halo_pen.color().alphaF(), 0.20, places=2)
        self.assertAlmostEqual(core_pen.color().alphaF(), 0.90, places=2)
        self.assertAlmostEqual(halo_pen.widthF() / core_pen.widthF(), 4.0, places=2)

        # Renderiza nos temas claro e escuro sem falhas
        self.assertFalse(c.grab().isNull())
        c.set_theme(theme.palette(theme.DARK))
        self.assertFalse(c.grab().isNull())

        # Ao soltar a caneta, inicia o timer de espera (~900 ms) mantendo traços visíveis sem ponto final
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 282, 212, 0.0))
        self.assertFalse(c.has_laser_dot)
        self.assertTrue(c._laser_hold_timer.isActive())
        self.assertFalse(c._laser_timer.isActive())

        # Durante a espera (~300 ms), traços ainda permanecem 100% visíveis
        QTest.qWait(300)
        self.assertEqual(c.laser_segment_count, 1)
        self.assertFalse(c.has_laser_dot)
        self.assertEqual(c._laser_segments[0].opacity(), 1.0)

        # Após 900 ms + meio fade-out (~700 ms adicionais -> ~1000 ms totais): fade-out em andamento
        QTest.qWait(700)
        if c.laser_segment_count > 0:
            self.assertTrue(c._laser_timer.isActive())
            self.assertLess(c._laser_segments[0].opacity(), 0.95)

        # Após conclusão do fade-out (~250 ms), todos os itens desaparecem da cena e os timers param
        QTest.qWait(320)
        self.assertEqual(c.laser_segment_count, 0)
        self.assertFalse(c.has_laser_dot)
        self.assertFalse(c._laser_hold_timer.isActive())
        self.assertFalse(c._laser_timer.isActive())
        self.assertFalse(any(isinstance(it, (LaserDotItem, LaserSegmentItem)) for it in c.scene().items()))

        # Fallback por mouse pressionado também gera rastro efêmero sem ponto extra
        c._last_tablet_ts = 0.0
        QTest.mousePress(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(160, 200))
        self.assertFalse(c.has_laser_dot)
        for dx in (20, 45, 75, 110):
            QTest.mouseMove(c.viewport(), QPoint(160 + dx, 200 + dx // 2))
        QTest.mouseRelease(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(270, 255))
        self.assertEqual(c.laser_segment_count, 1)
        self.assertTrue(c._laser_hold_timer.isActive())
        self.assertEqual(c.stroke_count, 0)
        c.clear_laser()
        self.assertEqual(c.laser_segment_count, 0)
        self.assertFalse(c.has_laser_dot)
        self.assertFalse(c._laser_hold_timer.isActive())
        self.assertFalse(c._laser_timer.isActive())

    def test_laser_repress_pauses_hold_and_cancels_fadeout(self) -> None:
        c = self.canvas
        c.set_tool(TOOL_LASER)
        c._last_tablet_ts = 0.0

        # 1º traço com laser e soltura
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 100, 100, 0.7))
        for i in range(1, 6):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 100 + i * 20, 100 + i * 5, 0.7))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 200, 125, 0.0))
        first_count = c.laser_segment_count
        self.assertEqual(first_count, 1)
        self.assertTrue(c._laser_hold_timer.isActive())

        # Aguarda 500 ms (< 900 ms) e volta a encostar a caneta: cancela o timer e preserva traço anterior
        QTest.qWait(500)
        self.assertEqual(c.laser_segment_count, first_count)
        self.assertTrue(c._laser_hold_timer.isActive())

        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 100, 180, 0.7))
        self.assertFalse(c._laser_hold_timer.isActive())
        self.assertFalse(c._laser_timer.isActive())
        self.assertEqual(c.laser_segment_count, first_count + 1)

        for i in range(1, 6):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 100 + i * 20, 180 + i * 5, 0.7))
        self.assertEqual(c.laser_segment_count, first_count + 1)

        # Mesmo passando mais 550 ms (> 900 ms desde a 1ª soltura), continua 100% visível porque está pressionado
        QTest.qWait(550)
        self.assertEqual(c.laser_segment_count, first_count + 1)
        self.assertTrue(all(seg.opacity() == 1.0 for seg in c._laser_segments))

        # Solta o 2º traço e dispara fade-out; pressionar no meio do fade-out cancela e restaura opacidade 1.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 200, 205, 0.0))
        self.assertTrue(c._laser_hold_timer.isActive())
        c._laser_hold_timer.stop()
        c._start_laser_fadeout()
        QTest.qWait(90)
        self.assertTrue(c._laser_timer.isActive())
        self.assertLess(c._laser_segments[0].opacity(), 0.95)

        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 120, 240, 0.7))
        self.assertFalse(c._laser_timer.isActive())
        self.assertTrue(all(seg.opacity() == 1.0 for seg in c._laser_segments))

        # Solta definitivamente e confirma limpeza automática após espera + fade-out
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 120, 240, 0.0))
        self.assertTrue(c._laser_hold_timer.isActive())
        QTest.qWait(LASER_HOLD_MS + int(LASER_FADEOUT_DURATION_S * 1000) + 180)
        self.assertEqual(c.laser_segment_count, 0)
        self.assertFalse(c.has_laser_dot)
        self.assertFalse(c._laser_hold_timer.isActive())
        self.assertFalse(c._laser_timer.isActive())
        self.assertEqual(c.stroke_count, 0)
        self.assertEqual(self.added, [])


class DrawingViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.view = DrawingView(use_opengl=False, autosave_ms=20, settings=self.settings)
        self.view.resize(900, 700)
        self.view.apply_theme(theme.palette(theme.LIGHT))
        self.view.show()
        self.view.canvas.reset_view()
        self._app.processEvents()

    def tearDown(self) -> None:
        import gc

        self.view.close()
        self.view.deleteLater()
        self._app.processEvents()
        gc.collect()
        self._tmp.cleanup()

    def _draw(self, y: float) -> None:
        c = self.view.canvas
        c._last_tablet_ts = 0.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 100, y, 0.3))
        for i in range(1, 8):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 100 + i * 15, y + i * 4, 0.3 + i * 0.08))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 205, y + 28, 0.0))

    def test_tools_colors_and_widths(self) -> None:
        v = self.view
        v.select_color_slot(1)  # blue
        v.width_btns["highlighter"].click()
        self.assertEqual(v.canvas.color, "blue")
        self.assertTrue(v.canvas.is_highlighter)
        v.eraser_btn.click()
        self.assertEqual(v.canvas.tool, TOOL_ERASER)
        v.select_color_slot(2)  # green -> escolher cor volta para a caneta
        self.assertEqual(v.canvas.tool, TOOL_PEN)
        self.assertTrue(v.pen_btn.isChecked())
        v.set_width_preset("thin")
        self.assertFalse(v.canvas.is_highlighter)
        v.select_color_slot(4)  # red
        self.assertEqual(v.canvas.color, "red")
        v.select_color_slot(5)  # purple
        self.assertEqual(v.canvas.color, "purple")
        self.assertEqual(len(v._color_slots), 6)
        self.assertEqual(list(v.width_btns.keys()), ["highlighter"])

    def test_quick_color_swatches_and_three_standard_sizes(self) -> None:
        v = self.view
        v.resize(1100, 720)
        v.show()
        self._app.processEvents()

        # Swatches de cor e tamanhos não duplicam mais na barra superior; ficam na barra direita
        self.assertFalse(hasattr(v, "color_picker_btn"))
        self.assertFalse(hasattr(v, "color_slot_buttons"))
        self.assertTrue(v.context_tool_dock.isVisible())
        self.assertTrue(v.context_tool_dock.custom_color_btn.isVisible())

        for swatch in v.context_tool_dock.color_swatch_btns:
            swatch.click()
            self.assertTrue(swatch.isChecked())

        # 3 tamanhos padrão na Caneta (1.6, 2.6, 4.2 px) via popover da barra direita
        for key, expected_w in (("thin", 1.6), ("medium", 2.6), ("thick", 4.2)):
            v.context_thickness_popover.buttons[key].click()
            self.assertEqual(v.canvas.tool, TOOL_PEN)
            self.assertFalse(v.canvas.is_highlighter)
            self.assertAlmostEqual(v.canvas.pen_width, expected_w, places=2)
            self.assertTrue(v.context_thickness_popover.buttons[key].isChecked())
            for other in ("thin", "medium", "thick"):
                if other != key:
                    self.assertFalse(v.context_thickness_popover.buttons[other].isChecked())

        # Equivalentes proporcionais quando o Marca-texto está ativo (10, 16, 24 px)
        v.width_btns["highlighter"].click()
        self.assertTrue(v.canvas.is_highlighter)
        for key, expected_w in (("thin", 10.0), ("medium", 16.0), ("thick", 24.0)):
            v.context_thickness_popover.buttons[key].click()
            self.assertEqual(v.canvas.tool, TOOL_PEN)
            self.assertTrue(v.canvas.is_highlighter)
            self.assertTrue(v.width_btns["highlighter"].isChecked())
            self.assertAlmostEqual(v.canvas.pen_width, expected_w, places=2)
            self.assertTrue(v.context_thickness_popover.buttons[key].isChecked())

    def test_undo_redo_for_added_and_erased_strokes(self) -> None:
        v = self.view
        self._draw(100)
        self._draw(300)
        self.assertEqual(v.canvas.stroke_count, 2)
        v.undo()
        self.assertEqual(v.canvas.stroke_count, 1)
        v.redo()
        self.assertEqual(v.canvas.stroke_count, 2)

        v.set_tool(TOOL_ERASER)
        c = v.canvas
        c._last_tablet_ts = 0.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 160, 100 + 4 * 4, 0.5))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 160, 116, 0.0))
        self.assertEqual(c.stroke_count, 1)
        v.undo()  # desfaz a borracha
        self.assertEqual(c.stroke_count, 2)
        v.redo()
        self.assertEqual(c.stroke_count, 1)
        self.assertTrue(v.redo_btn.isEnabled() is False)

    def test_autosave_roundtrip_and_status(self) -> None:
        path = storage.create_drawing(self.root, "Caderno")
        v = self.view
        states: list[tuple[int, bool]] = []
        v.metaChanged.connect(lambda n, d: states.append((n, d)))
        v.load_file(path)
        self.assertEqual(states[-1], (0, False))
        self.assertFalse(v.is_dirty)

        v.select_color_slot(3)  # orange
        v.width_btns["highlighter"].click()
        self._draw(120)
        self.assertTrue(v.is_dirty)
        self.assertEqual(states[-1], (1, True))

        QTest.qWait(150)  # debounce de 20 ms
        v.wait_for_async_saves(3000)
        self._app.processEvents()
        self.assertFalse(v.is_dirty)
        self.assertEqual(states[-1], (1, False))
        saved = loads_document(storage.read_note(path))
        self.assertEqual(len(saved.strokes), 1)
        s0 = saved.strokes[0]
        self.assertEqual((s0.color, s0.width, s0.highlighter), ("orange", 16.0, True))
        self.assertGreaterEqual(len(s0.points), 6)

        # Alterar o fundo também persiste
        v.cycle_background()
        self.assertTrue(v.is_dirty)
        self.assertTrue(v.flush())
        self.assertEqual(loads_document(storage.read_note(path)).background, v.canvas.background)

        # Reabrir reconstrói os traços e mantém "Salvo"
        v2 = DrawingView(use_opengl=False, settings=self.settings)
        v2.load_file(path)
        try:
            self.assertEqual(v2.canvas.stroke_count, 1)
            self.assertFalse(v2.is_dirty)
            self.assertEqual(v2.canvas.background, v.canvas.background)
            item = next(iter(v2.canvas._items.values()))
            self.assertIsInstance(item, StrokeItem)
            self.assertEqual(item.stroke.points, s0.points)
        finally:
            v2.close()
            v2.deleteLater()
            self._app.processEvents()

    def test_corrupt_file_is_rejected_and_not_overwritten(self) -> None:
        path = self.root / "ruim.taedraw"
        path.write_text("{isso nao e json", encoding="utf-8")
        with self.assertRaises(DrawingFormatError):
            self.view.load_file(path)
        self.assertEqual(path.read_text(encoding="utf-8"), "{isso nao e json")

    def test_toolbar_docked_full_width_above_canvas_in_both_themes(self) -> None:
        v = self.view
        v.resize(1024, 768)
        v.show()
        self._app.processEvents()
        for name, expected_desk in (
            (theme.LIGHT, "#EAE6DE"),
            (theme.DARK, "#13151A"),
            (theme.BLUE, "#1C1F24"),
        ):
            v.apply_theme(theme.palette(name))
            self._app.processEvents()
            self.assertEqual(v.canvas._gutter, expected_desk)
            self.assertFalse(v.grab().isNull())
        tb = v._toolbar
        self.assertTrue(tb.isVisible())
        self.assertEqual(tb.x(), 0)
        self.assertEqual(tb.y(), 0)
        self.assertEqual(tb.width(), v.width())
        self.assertEqual(tb.height(), 48)
        self.assertEqual(v.eraser_btn.iconSize().width(), 20)
        self.assertEqual(v.eraser_btn.iconSize().height(), 20)
        self.assertGreaterEqual(v.canvas.y(), tb.y() + tb.height())
        self.assertTrue(v.pen_preset_dock.isHidden())
        self.assertAlmostEqual(v.canvas._scene.sceneRect().top(), -24.0, places=1)
        self.assertIsNone(v.canvas._pages[0].graphicsEffect())
        self.assertTrue(v.canvas._pages[0].has_page_shadow)
        qss_dark = theme.stylesheet(theme.palette(theme.DARK))
        qss_light = theme.stylesheet(theme.palette(theme.LIGHT))
        self.assertIn("QFrame#DrawToolbar", qss_dark)
        self.assertIn("border-radius: 0px;", qss_dark)
        self.assertIn("background: #FAF9F6;", qss_light)
        self.assertIn("background: #F0EEE8;", qss_light)
        self.assertIn("QToolButton#DrawZoomBtn", qss_dark)

    def test_switching_from_highlighter_to_pen_and_other_tools(self) -> None:
        v = self.view
        hl_btn = v.width_btns["highlighter"]

        # Ativa marca-texto e garante que pen_btn não fica marcado simultaneamente
        hl_btn.click()
        self.assertEqual(v.canvas.tool, TOOL_PEN)
        self.assertTrue(v.canvas.is_highlighter)
        self.assertTrue(hl_btn.isChecked())
        self.assertFalse(v.pen_btn.isChecked())

        # Clicar de volta em pen_btn sai imediatamente do marca-texto para a caneta
        v.pen_btn.click()
        self.assertEqual(v.canvas.tool, TOOL_PEN)
        self.assertFalse(v.canvas.is_highlighter)
        self.assertTrue(v.pen_btn.isChecked())
        self.assertFalse(hl_btn.isChecked())
        self.assertFalse(v.pen_popover.isVisible())

        # Sair do marca-texto para todas as demais ferramentas e voltar para a caneta
        other_tools = (
            (v.eraser_btn, TOOL_ERASER),
            (v.lasso_btn, TOOL_LASSO),
            (v.insert_space_btn, TOOL_INSERT_SPACE),
            (v.select_btn, TOOL_SELECT),
            (v.hand_btn, TOOL_HAND),
            (v.laser_btn, TOOL_LASER),
        )
        for btn, expected_tool in other_tools:
            hl_btn.click()
            self.assertTrue(v.canvas.is_highlighter)
            self.assertTrue(hl_btn.isChecked())

            btn.click()
            self.assertEqual(v.canvas.tool, expected_tool)
            self.assertTrue(btn.isChecked())
            self.assertFalse(hl_btn.isChecked())
            self.assertFalse(v.pen_btn.isChecked())

            # Voltar para caneta a partir da outra ferramenta também desativa highlighter
            v.pen_btn.click()
            self.assertEqual(v.canvas.tool, TOOL_PEN)
            self.assertFalse(v.canvas.is_highlighter)
            self.assertTrue(v.pen_btn.isChecked())
            self.assertFalse(hl_btn.isChecked())
            self.assertFalse(btn.isChecked())

    def test_zoom_anchor_and_reset_view_button(self) -> None:
        v = self.view
        c = v.canvas
        c.reset_view()
        self.assertEqual(v.reset_zoom_btn.text(), "100%")

        # Zoom ancorado sob o cursor mantém o mesmo ponto da página sob o cursor
        anchor = QPointF(420.0, 260.0)
        scene_before = c._to_scene(anchor)
        c.zoom_by(2.0, anchor_pos=anchor)
        scene_after = c._to_scene(anchor)
        self.assertAlmostEqual(scene_before.x(), scene_after.x(), delta=3.0)
        self.assertAlmostEqual(scene_before.y(), scene_after.y(), delta=3.0)
        self.assertEqual(v.reset_zoom_btn.text(), "200%")

        # Clicar no botão de reset restaura 100% e centraliza a página na área útil à direita do dock
        v.reset_zoom_btn.click()
        self.assertEqual(v.reset_zoom_btn.text(), "100%")
        vp_center = QPointF((c.viewport().width() + c.left_dock_padding) / 2.0, c.viewport().height() / 2.0)
        self.assertAlmostEqual(c._to_scene(vp_center).x(), PAGE_WIDTH / 2.0, delta=6.0)

    def test_draw_toolbar_icon_only_add_page_and_neutral_active_style(self) -> None:
        from mdnotes import i18n, theme

        v = self.view
        prev_lang = i18n.get_language()
        try:
            i18n.set_language("en")
            v.retranslate_ui()
            self.assertEqual(v.add_page_btn.text(), "")
            self.assertEqual(v.add_page_btn.toolButtonStyle(), Qt.ToolButtonStyle.ToolButtonIconOnly)
            self.assertEqual(v.add_page_btn.toolTip(), "Add page")

            i18n.set_language("pt_BR")
            v.retranslate_ui()
            self.assertEqual(v.add_page_btn.text(), "")
            self.assertEqual(v.add_page_btn.toolTip(), "Nova página")
        finally:
            i18n.set_language(prev_lang)
            v.retranslate_ui()

        # Zoom e tela cheia agrupados no mesmo bloco à direita
        self.assertIs(v.reset_zoom_btn.parent(), v._view_group_frame)
        self.assertIs(v.focus_mode_btn.parent(), v._view_group_frame)

        # Estilo neutro elevado do DrawToolBtn:checked nos 3 temas (sem preenchimento azul isolado no claro)
        qss_light = theme.stylesheet(theme.palette(theme.LIGHT))
        qss_dark = theme.stylesheet(theme.palette(theme.DARK))
        qss_blue = theme.stylesheet(theme.palette(theme.BLUE))
        for qss, expected_bg in (
            (qss_light, "#FFFFFF"),
            (qss_dark, "#2C313C"),
            (qss_blue, "#385A8A"),
        ):
            idx = qss.index("QToolButton#DrawToolBtn:checked")
            block = qss[idx : idx + 220]
            self.assertIn(f"background: {expected_bg};", block)

        # Anel fino do swatch ativo com padding interno
        idx_sw = qss_light.index("QToolButton#DrawColorSwatchBtn:checked")
        sw_block = qss_light[idx_sw : idx_sw + 180]
        self.assertIn("border: 1.5px solid", sw_block)
        self.assertIn("padding: 2px;", sw_block)

    def test_pagination_chevron_buttons_visible_when_disabled_and_enabled(self) -> None:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon

        from mdnotes import theme

        v = self.view
        self.assertEqual(v.prev_page_btn.objectName(), "DrawPageNavBtn")
        self.assertEqual(v.next_page_btn.objectName(), "DrawPageNavBtn")

        # Em página única (1 / 1), ambos ficam desabilitados mas com pixmap visível (~45% de opacidade)
        self.assertFalse(v.prev_page_btn.isEnabled())
        self.assertFalse(v.next_page_btn.isEnabled())

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            p = theme.palette(theme_name)
            v.apply_theme(p)
            qss = theme.stylesheet(p)
            idx_nav = qss.index("QToolButton#DrawPageNavBtn {")
            self.assertIn("padding: 0px;", qss[idx_nav : idx_nav + 140])

            for btn in (v.prev_page_btn, v.next_page_btn):
                normal_img = btn.icon().pixmap(QSize(14, 14), QIcon.Mode.Normal).toImage()
                disabled_img = btn.icon().pixmap(QSize(14, 14), QIcon.Mode.Disabled).toImage()
                max_normal_alpha = max(
                    normal_img.pixelColor(x, y).alpha()
                    for x in range(normal_img.width())
                    for y in range(normal_img.height())
                )
                max_disabled_alpha = max(
                    disabled_img.pixelColor(x, y).alpha()
                    for x in range(disabled_img.width())
                    for y in range(disabled_img.height())
                )
                self.assertGreaterEqual(max_normal_alpha, 215)
                self.assertGreaterEqual(max_disabled_alpha, 95)
                self.assertLessEqual(max_disabled_alpha, 150)

        # Ao adicionar uma 2ª página, os botões alternam para habilitado corretamente
        v.insert_blank_page_after_current()
        self._app.processEvents()
        self.assertTrue(v.prev_page_btn.isEnabled())
        self.assertFalse(v.next_page_btn.isEnabled())
        v.go_prev_page()
        self._app.processEvents()
        self.assertFalse(v.prev_page_btn.isEnabled())
        self.assertTrue(v.next_page_btn.isEnabled())

    def test_dropdown_tool_icons_match_base_tool_glyph_scale(self) -> None:
        from PySide6.QtCore import QSize

        from mdnotes import icons, theme

        def _vertical_span(img: QImage, max_x: int) -> tuple[int, int]:
            ys = [
                y
                for y in range(img.height())
                for x in range(min(max_x, img.width()))
                if img.pixelColor(x, y).alpha() > 20
            ]
            self.assertTrue(ys)
            return min(ys), max(ys)

        v = self.view
        base_h = v.eraser_btn.iconSize().height()
        base_btn_w = v.eraser_btn.width()
        self.assertEqual(base_h, 20)
        for btn in (v.pen_btn, v.chalk_btn):
            self.assertEqual(btn.iconSize().height(), base_h)
            self.assertGreater(btn.iconSize().width(), base_h)
            # Botão com seta mantém ritmo horizontal compacto (sem folga excessiva além do chevron)
            self.assertLessEqual(btn.width() - base_btn_w, 5)
            self.assertGreaterEqual(btn.width() - btn.iconSize().width(), 10)
            self.assertLessEqual(btn.width() - btn.iconSize().width(), 12)

        for theme_name in (theme.LIGHT, theme.DARK, theme.BLUE):
            p = theme.palette(theme_name)
            v.apply_theme(p)
            for btn, name in ((v.pen_btn, "pen"), (v.chalk_btn, "chalk")):
                drop_pm = btn.icon().pixmap(btn.iconSize(), 2.0)
                drop_img = drop_pm.toImage()
                dpr = drop_pm.devicePixelRatio()
                standalone_pm = icons.icon(name, p.text_strong, size=base_h, stroke=1.9).pixmap(
                    QSize(base_h, base_h), 2.0
                )
                standalone_img = standalone_pm.toImage()

                # O glifo principal na região esquerda (0..20px lógicos) mantém exatamente a mesma altura útil
                drop_span = _vertical_span(drop_img, int(round(base_h * dpr)))
                base_span = _vertical_span(standalone_img, standalone_img.width())
                self.assertEqual(drop_span, base_span)

                # A setinha ▾ está presente na região direita, sem ser cortada e sem sobra excessiva
                chev_start_x = int(round(20.5 * dpr))
                chev_xs = [
                    x
                    for y in range(drop_img.height())
                    for x in range(chev_start_x, drop_img.width())
                    if drop_img.pixelColor(x, y).alpha() > 20
                ]
                self.assertTrue(chev_xs)
                self.assertLess(max(chev_xs), drop_img.width() - 1)
                self.assertGreaterEqual(max(chev_xs), drop_img.width() - int(round(2.5 * dpr)))

    def test_pen_popover_toggle_positioning_and_autoclose(self) -> None:
        v = self.view
        pop = v.pen_popover
        self.assertFalse(pop.isVisible())

        # Com a borracha selecionada, clicar em Caneta apenas seleciona a caneta (não abre popover)
        v.eraser_btn.click()
        self.assertEqual(v.canvas.tool, TOOL_ERASER)
        v.pen_btn.click()
        self.assertEqual(v.canvas.tool, TOOL_PEN)
        self.assertFalse(pop.isVisible())

        # Clicar novamente em Caneta (já selecionada) abre o popover logo abaixo do ícone
        v.pen_btn.click()
        self._app.processEvents()
        self.assertTrue(pop.isVisible())
        self.assertGreaterEqual(pop.y(), v._toolbar.y() + v._toolbar.height())

        # Renderização nos temas claro e escuro + presença do QSS sem acentos vermelhos
        for name in (theme.LIGHT, theme.DARK):
            p = theme.palette(name)
            v.apply_theme(p)
            self.assertFalse(pop.grab().isNull())
            qss = theme.stylesheet(p)
            self.assertIn("QFrame#PenPopover", qss)
            self.assertIn("QSlider#PenSlider", qss)
            pop_qss = qss[qss.index("QFrame#PenPopover"):qss.index("/* ---------- Barras de rolagem")]
            self.assertNotIn(p.danger, pop_qss)

        # Clicar novamente em Caneta fecha o popover
        v.pen_btn.click()
        self.assertFalse(pop.isVisible())

        # Começar a desenhar no canvas (TabletPress) fecha o popover automaticamente
        v.pen_btn.click()
        self.assertTrue(pop.isVisible())
        v.canvas.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 200, 320, 0.6))
        v.canvas.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 200, 320, 0.0))
        self.assertFalse(pop.isVisible())

        # Clicar fora do popover (viewport do canvas com mouse) também fecha automaticamente
        v.canvas._last_tablet_ts = 0.0
        v.pen_btn.click()
        self.assertTrue(pop.isVisible())
        QTest.mousePress(v.canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(700, 500))
        QTest.mouseRelease(v.canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(700, 500))
        self._app.processEvents()
        self.assertFalse(pop.isVisible())

        # Trocar para borracha fecha o popover
        v.pen_btn.click()
        self.assertTrue(pop.isVisible())
        v.eraser_btn.click()
        self.assertFalse(pop.isVisible())

    def test_pen_popover_live_preview_sliders_and_persistence(self) -> None:
        v = self.view
        pop = v.pen_popover
        v.pen_btn.click()
        self.assertTrue(pop.isVisible())

        pts_before = pop.preview.preview_points()
        pop.width_slider.setValue(56)          # 5.6 px
        pop.sensitivity_slider.setValue(0)     # 0% (monoline)
        pop.curve_slider.setValue(35)          # +35 (firme)
        pop.smoothing_slider.setValue(80)      # 80%
        self._app.processEvents()

        self.assertEqual(pop.width_value_label.text(), "5.6 px")
        self.assertEqual(pop.sensitivity_value_label.text(), "0%")
        self.assertEqual(pop.curve_value_label.text(), "+35")
        self.assertEqual(pop.smoothing_value_label.text(), "80%")

        expected = PenSettings(espessura=5.6, sensibilidade_pressao=0, curva_gamma=35, suavizacao=80)
        self.assertEqual(v.canvas.pen_settings, expected)
        self.assertAlmostEqual(v.canvas.pen_width, 5.6, places=2)
        self.assertFalse(v.canvas.is_highlighter)
        self.assertFalse(pop.preview.grab().isNull())

        pts_after = pop.preview.preview_points()
        self.assertNotEqual(pts_before, pts_after)
        self.assertTrue(all(abs(p - 1.0) < 1e-6 for _x, _y, p in pts_after))

        self.assertFalse(pop.side_button_eraser_toggle.isChecked())

        # JSON salvo nas configurações locais contém as chaves esperadas
        raw_saved = self.settings.value(PEN_SETTINGS_KEY, "", str)
        self.assertEqual(
            json.loads(raw_saved),
            {
                "espessura": 5.6,
                "sensibilidade_pressao": 0,
                "curva_gamma": 35,
                "suavizacao": 80,
                "ajuste_formas": True,
                "riscar_apagar": True,
                "botao_borracha": False,
            },
        )

        # Nova instância de DrawingView restaura automaticamente as preferências da caneta
        v2 = DrawingView(use_opengl=False, settings=self.settings)
        try:
            self.assertEqual(v2.canvas.pen_settings, expected)
            self.assertAlmostEqual(v2.canvas.pen_width, 5.6, places=2)
            self.assertEqual(v2.pen_popover.pen_settings(), expected)
            self.assertEqual(v2.pen_popover.width_slider.value(), 56)
            self.assertEqual(v2.pen_popover.sensitivity_slider.value(), 0)
            self.assertEqual(v2.pen_popover.curve_slider.value(), 35)
            self.assertEqual(v2.pen_popover.smoothing_slider.value(), 80)

            # Botão "Padrão" restaura e persiste os valores padrão
            v2.pen_popover.reset_btn.click()
            self.assertEqual(v2.canvas.pen_settings, PenSettings())
            self.assertEqual(
                PenSettings.from_json(self.settings.value(PEN_SETTINGS_KEY, "", str)),
                PenSettings(),
            )
        finally:
            v2.close()
            v2.deleteLater()
            self._app.processEvents()

    def test_shape_snap_toggle_and_taedraw_persistence(self) -> None:
        v = self.view
        pop = v.pen_popover
        path = storage.create_drawing(self.root, "Formas")
        v.load_file(path)

        # Toggle no popover desativa/ativa e persiste em QSettings
        self.assertTrue(pop.shape_snap_toggle.isChecked())
        pop.shape_snap_toggle.click()
        self.assertFalse(pop.shape_snap_toggle.isChecked())
        self.assertFalse(v.canvas.pen_settings.ajuste_formas)

        v_reloaded = DrawingView(use_opengl=False, settings=self.settings)
        try:
            self.assertFalse(v_reloaded.canvas.pen_settings.ajuste_formas)
            self.assertFalse(v_reloaded.pen_popover.shape_snap_toggle.isChecked())
        finally:
            v_reloaded.close()
            v_reloaded.deleteLater()
            self._app.processEvents()

        # Reativa e desenha um retângulo com Draw-and-Hold -> salva e recarrega do .taedraw
        pop.shape_snap_toggle.click()
        self.assertTrue(v.canvas.pen_settings.ajuste_formas)
        c = v.canvas
        c._hold_timer.setInterval(40)
        snapped: list[str] = []
        c.shapeSnapped.connect(snapped.append)

        corners = [(160, 160), (340, 160), (340, 270), (160, 270)]
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, corners[0][0], corners[0][1], 0.7))
        for i in range(4):
            a, b = corners[i], corners[(i + 1) % 4]
            for s in range(1, 9):
                t = s / 8.0
                c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), 0.7))
        QTest.qWait(90)
        self.assertEqual(snapped, ["rectangle"])
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, corners[0][0], corners[0][1], 0.0))

        self.assertTrue(v.flush())
        doc = loads_document(storage.read_note(path))
        self.assertEqual(len(doc.strokes), 1)
        self.assertGreaterEqual(len(doc.strokes[0].points), 5)

        # Desfazer e refazer funcionam normalmente com formas convertidas
        v.undo()
        self.assertEqual(c.stroke_count, 0)
        v.redo()
        self.assertEqual(c.stroke_count, 1)

    def test_scribble_erase_toggle_undo_and_autosave(self) -> None:
        v = self.view
        pop = v.pen_popover
        path = storage.create_drawing(self.root, "RabiscoApagar")
        v.load_file(path)

        # Desenha dois traços (caneta + marca-texto) e salva
        v.set_width_preset("medium")
        self._draw(180)
        v.width_btns["highlighter"].click()
        self._draw(190)
        v.pen_btn.click()
        v.set_width_preset("medium")
        self.assertTrue(v.flush())
        self.assertFalse(v.is_dirty)
        self.assertEqual(v.canvas.stroke_count, 2)

        # Rabisca em zigue-zague sobre os dois traços -> apaga ambos e dispara auto-save
        c = v.canvas
        c._last_tablet_ts = 0.0
        zig = [(105, 175), (205, 185), (110, 198), (200, 206), (112, 218), (202, 224)]
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, zig[0][0], zig[0][1], 0.7))
        for a, b in zip(zig, zig[1:]):
            for s in range(1, 5):
                t = s / 4.0
                c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), 0.7))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, zig[-1][0], zig[-1][1], 0.0))

        self.assertEqual(c.stroke_count, 0)
        self.assertTrue(v.is_dirty)
        deadline = time.monotonic() + 5.0
        while v.is_dirty and time.monotonic() < deadline:
            QTest.qWait(20)
            v.wait_for_async_saves(200)
            self._app.processEvents()
        self.assertFalse(v.is_dirty)
        self.assertEqual(len(loads_document(storage.read_note(path)).strokes), 0)

        # Um único Ctrl+Z (undo) restaura todos os traços apagados de uma vez
        v.undo()
        self.assertEqual(c.stroke_count, 2)
        v.redo()
        self.assertEqual(c.stroke_count, 0)
        v.undo()
        self.assertEqual(c.stroke_count, 2)

        # Desativar o toggle "Riscar para apagar" persiste e impede apagamento por rabisco
        self.assertTrue(pop.scribble_erase_toggle.isChecked())
        pop.scribble_erase_toggle.click()
        self.assertFalse(pop.scribble_erase_toggle.isChecked())
        self.assertFalse(c.pen_settings.riscar_apagar)

        v_reloaded = DrawingView(use_opengl=False, settings=self.settings)
        try:
            self.assertFalse(v_reloaded.canvas.pen_settings.riscar_apagar)
            self.assertFalse(v_reloaded.pen_popover.scribble_erase_toggle.isChecked())
        finally:
            v_reloaded.close()
            v_reloaded.deleteLater()
            self._app.processEvents()

        # Com toggle desligado, o mesmo zigue-zague vira um traço normal sem apagar os anteriores
        c._last_tablet_ts = 0.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, zig[0][0], zig[0][1], 0.7))
        for a, b in zip(zig, zig[1:]):
            for s in range(1, 5):
                t = s / 4.0
                c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), 0.7))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, zig[-1][0], zig[-1][1], 0.0))
        self.assertEqual(c.stroke_count, 3)

    def test_paste_image_from_clipboard_move_resize_undo_and_reload(self) -> None:
        v = self.view
        c = v.canvas
        path = storage.create_drawing(self.root, "ComImagem")
        v.load_file(path)

        # Cola uma QImage da área de transferência (como print de tela)
        qimg = QImage(320, 180, QImage.Format.Format_ARGB32)
        qimg.fill(QColor("#3f6f9f"))
        clipboard = QApplication.clipboard()
        clipboard.setImage(qimg)
        try:
            self.assertTrue(v.paste_from_clipboard())
        finally:
            clipboard.clear()

        self.assertEqual(c.image_count, 1)
        img = c.images()[0]
        self.assertTrue(img.src.startswith("assets/"))
        self.assertTrue((self.root / img.src).is_file())
        self.assertEqual(c.selected_image_id, img.id)

        # Camada da imagem fica atrás do marca-texto e da caneta
        img_item = c._image_items[img.id]
        self.assertEqual(img_item.zValue(), Z_IMAGE)
        self.assertLess(Z_IMAGE, Z_HIGHLIGHTER)
        self.assertLess(Z_HIGHLIGHTER, Z_PEN)

        # Arrasta a imagem pelo centro para movê-la e verifica undo/redo
        orig_x, orig_y, orig_w, orig_h = img.x, img.y, img.width, img.height
        c._last_tablet_ts = 0.0
        center_vp = c.mapFromScene(QPointF(orig_x + orig_w / 2.0, orig_y + orig_h / 2.0))
        moved_vp = QPoint(center_vp.x() + 50, center_vp.y() + 40)
        QTest.mousePress(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center_vp)
        QTest.mouseMove(c.viewport(), moved_vp)
        QTest.mouseRelease(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, moved_vp)
        self._app.processEvents()

        moved = c.images()[0]
        moved_x, moved_y = moved.x, moved.y
        self.assertGreater(moved_x, orig_x + 20.0)
        self.assertGreater(moved_y, orig_y + 15.0)
        v.undo()
        self.assertAlmostEqual(c.images()[0].x, orig_x, delta=1.0)
        self.assertAlmostEqual(c.images()[0].y, orig_y, delta=1.0)
        v.redo()
        self.assertAlmostEqual(c.images()[0].x, moved_x, delta=1.0)
        self.assertAlmostEqual(c.images()[0].y, moved_y, delta=1.0)

        # Redimensiona pela alça inferior direita preservando a proporção (320:180)
        cur = c.images()[0]
        pre_x, pre_y, pre_w, pre_h = cur.x, cur.y, cur.width, cur.height
        br_vp = c.mapFromScene(QPointF(pre_x + pre_w, pre_y + pre_h))
        bigger_vp = QPoint(br_vp.x() + 80, br_vp.y() + 45)
        QTest.mousePress(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, br_vp)
        QTest.mouseMove(c.viewport(), bigger_vp)
        QTest.mouseRelease(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, bigger_vp)
        self._app.processEvents()

        resized = c.images()[0]
        res_x, res_y, res_w, res_h = resized.x, resized.y, resized.width, resized.height
        self.assertGreater(res_w, pre_w + 30.0)
        self.assertAlmostEqual(res_w / res_h, 320.0 / 180.0, delta=0.05)
        v.undo()
        self.assertAlmostEqual(c.images()[0].width, pre_w, delta=1.0)
        v.redo()
        self.assertAlmostEqual(c.images()[0].width, res_w, delta=1.0)

        # Borracha de traço passando por cima da imagem não apaga a imagem
        v.eraser_btn.click()
        self.assertIsNone(c.selected_image_id)
        mid_vp = c.mapFromScene(QPointF(res_x + res_w / 2.0, res_y + res_h / 2.0))
        QTest.mousePress(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, mid_vp)
        QTest.mouseMove(c.viewport(), QPoint(mid_vp.x() + 30, mid_vp.y() + 20))
        QTest.mouseRelease(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(mid_vp.x() + 30, mid_vp.y() + 20))
        self.assertEqual(c.image_count, 1)

        # Persiste no .taedraw e recarrega em uma nova DrawingView com pixmap válido
        self.assertTrue(v.flush())
        v2 = DrawingView(use_opengl=False, settings=self.settings)
        try:
            v2.load_file(path)
            self.assertEqual(v2.canvas.image_count, 1)
            reloaded = v2.canvas.images()[0]
            self.assertEqual(reloaded.src, img.src)
            self.assertAlmostEqual(reloaded.x, res_x, delta=0.5)
            self.assertAlmostEqual(reloaded.width, res_w, delta=0.5)
            self.assertFalse(v2.canvas._image_items[reloaded.id]._pixmap.isNull())
        finally:
            v2.close()
            v2.deleteLater()
            self._app.processEvents()

        # Ferramenta Selecionar + tecla Delete remove a imagem e Ctrl+Z restaura
        v.select_btn.click()
        self.assertEqual(c.tool, TOOL_SELECT)
        QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, mid_vp)
        self.assertEqual(c.selected_image_id, img.id)
        QTest.keyClick(c, Qt.Key.Key_Delete)
        self.assertEqual(c.image_count, 0)
        v.undo()
        self.assertEqual(c.image_count, 1)

    def test_paste_image_file_url_from_clipboard(self) -> None:
        v = self.view
        path = storage.create_drawing(self.root, "ColarArquivo")
        v.load_file(path)

        ext_dir = self.root / "_externo"
        ext_dir.mkdir()
        ext_png = ext_dir / "diagrama.png"
        qimg = QImage(200, 120, QImage.Format.Format_ARGB32)
        qimg.fill(QColor("#528562"))
        self.assertTrue(qimg.save(str(ext_png), "PNG"))

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(ext_png))])
        clipboard = QApplication.clipboard()
        clipboard.setMimeData(mime)
        try:
            self.assertTrue(v.paste_from_clipboard())
        finally:
            clipboard.clear()

        self.assertEqual(v.canvas.image_count, 1)
        img = v.canvas.images()[0]
        self.assertTrue(img.src.startswith("assets/"))
        self.assertTrue((self.root / img.src).is_file())
        self.assertAlmostEqual(img.width, 200.0, delta=1.0)
        self.assertAlmostEqual(img.height, 120.0, delta=1.0)

    def test_laser_toolbar_button_isolation_from_undo_counter_and_persistence(self) -> None:
        v = self.view
        path = storage.create_drawing(self.root, "LaserIsolado")
        v.load_file(path)

        # Desenha 1 traço real de caneta e salva no disco
        self._draw(160)
        self.assertTrue(v.flush())
        self.assertFalse(v.is_dirty)
        self.assertEqual(v.canvas.stroke_count, 1)
        saved_before = storage.read_note(path)

        # Ícone da ponteira laser existe e renderiza nos temas claro e escuro
        for name in (theme.LIGHT, theme.DARK):
            v.apply_theme(theme.palette(name))
            self.assertFalse(v.laser_btn.icon().isNull())
            self.assertFalse(v.grab().isNull())

        # Abrir popover da caneta e clicar no Laser fecha o popover e ativa TOOL_LASER
        v.pen_btn.click()
        self.assertTrue(v.pen_popover.isVisible())
        v.laser_btn.click()
        self.assertFalse(v.pen_popover.isVisible())
        self.assertEqual(v.canvas.tool, TOOL_LASER)
        self.assertTrue(v.laser_btn.isChecked())
        self.assertFalse(v.pen_btn.isChecked())
        self.assertFalse(v.eraser_btn.isChecked())
        self.assertFalse(v.select_btn.isChecked())

        # Trocar cor na paleta enquanto Laser está ativo mantém Laser selecionado
        v.select_color_slot(4)  # red
        self.assertEqual(v.canvas.tool, TOOL_LASER)
        self.assertEqual(v.canvas.color, "red")
        self.assertTrue(v.laser_btn.isChecked())

        meta_events: list[tuple[int, bool]] = []
        v.metaChanged.connect(lambda count, dirty: meta_events.append((count, dirty)))
        undo_count_before = v._undo.count()
        undo_index_before = v._undo.index()

        # Usa a ponteira laser via tabletEvent e mouseEvent sobre o canvas
        c = v.canvas
        c._last_tablet_ts = 0.0
        c.tabletEvent(_tablet_event(QEvent.Type.TabletPress, 130, 220, 0.8))
        for i in range(1, 8):
            c.tabletEvent(_tablet_event(QEvent.Type.TabletMove, 130 + i * 20, 220 + i * 6, 0.8))
        c.tabletEvent(_tablet_event(QEvent.Type.TabletRelease, 270, 262, 0.0))

        c._last_tablet_ts = 0.0
        QTest.mousePress(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(180, 300))
        for dx in (25, 55, 90):
            QTest.mouseMove(c.viewport(), QPoint(180 + dx, 300 - dx // 3))
        QTest.mouseRelease(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(270, 270))

        self.assertGreater(c.laser_segment_count, 0)

        # Isolamento estrito: não altera contador, não emite metaChanged, não suja arquivo, não entra no Undo
        self.assertEqual(c.stroke_count, 1)
        self.assertEqual(meta_events, [])
        self.assertFalse(v.is_dirty)
        self.assertFalse(v._save_timer.isActive())
        self.assertEqual(v._undo.count(), undo_count_before)
        self.assertEqual(v._undo.index(), undo_index_before)

        # Exportação e disco permanecem idênticos (nunca salva rastro do laser no .taedraw)
        self.assertEqual(sum(len(p.strokes) for p in c.export_pages()), 1)
        self.assertTrue(v.flush())
        self.assertEqual(storage.read_note(path), saved_before)
        self.assertEqual(len(loads_document(storage.read_note(path)).strokes), 1)

        # Ctrl+Z / Ctrl+Y continua operando exclusivamente sobre o traço real de caneta
        v.undo()
        self.assertEqual(c.stroke_count, 0)
        v.redo()
        self.assertEqual(c.stroke_count, 1)

    def test_custom_color_popover_slots_laser_reset_and_persistence(self) -> None:
        path = storage.create_drawing(self.root, "PaletaCustom")
        v = self.view
        v.load_file(path)

        # Painel embutido como QFrame filho do DrawingView (sem Qt.Popup / sem janela separada)
        self.assertIs(v.color_popover.parentWidget(), v)
        self.assertFalse(v.color_popover.isWindow())
        self.assertFalse(bool(v.color_popover.windowFlags() & Qt.WindowType.Popup))

        # Botão '+' na barra contextual direita abre o painel de cor customizada
        self.assertFalse(v.context_tool_dock.custom_color_btn.icon().isNull())
        v.pen_btn.click()
        self.assertTrue(v.pen_popover.isVisible())
        v.context_tool_dock.custom_color_btn.click()
        self._app.processEvents()
        self.assertFalse(v.pen_popover.isVisible())
        self.assertTrue(v.color_popover.isVisible())
        self.assertGreaterEqual(v.color_popover.y(), v._toolbar.y() + v._toolbar.height())

        # Arrastar o seletor HSV atualiza em memória em tempo real e só grava em QSettings ao soltar
        sv = v.color_popover.sat_val_picker
        w, h = sv.width(), sv.height()
        self.assertEqual(self.settings.value(COLOR_PALETTE_KEY, "", str), "")
        QTest.mousePress(sv, Qt.MouseButton.LeftButton, pos=QPoint(w // 2, h // 3))
        QTest.mouseMove(sv, QPoint(w - 6, h // 4))
        self.assertTrue(v.color_slots[0].startswith("#"))
        self.assertEqual(v.canvas.color, v.color_slots[0])
        self.assertEqual(self.settings.value(COLOR_PALETTE_KEY, "", str), "")  # ainda não gravou durante o arraste
        QTest.mouseRelease(sv, Qt.MouseButton.LeftButton, pos=QPoint(w - 6, h // 4))
        self.assertNotEqual(self.settings.value(COLOR_PALETTE_KEY, "", str), "")  # gravado ao soltar

        # Abrir seletor para o slot 2 (verde padrão) seleciona o slot e permite editar via HEX
        v.hide_color_popover()
        v.open_color_popover(2)
        self._app.processEvents()
        self.assertTrue(v.color_popover.isVisible())
        self.assertEqual(v._active_color_slot, 2)

        v.color_popover.hex_input.setText("#0e7c86")
        v.color_popover.hex_input.textEdited.emit("#0e7c86")
        self.assertEqual(v.color_slots[2], "#0e7c86")
        self.assertEqual(v.canvas.color, "#0e7c86")

        # Iniciar um traço diretamente no canvas fecha o painel automaticamente, persiste a cor e desenha sem travar
        self._draw(160)
        self.assertFalse(v.color_popover.isVisible())
        self.assertEqual(json.loads(self.settings.value(COLOR_PALETTE_KEY, "", str))[2], "#0e7c86")
        self.assertTrue(v.flush())
        saved_doc = loads_document(storage.read_note(path))
        self.assertEqual(saved_doc.strokes[0].color, "#0e7c86")

        # Trocar para outro slot e voltar para o slot customizado
        v.select_color_slot(1)
        self.assertEqual(v.canvas.color, "blue")
        v.select_color_slot(2)
        self.assertEqual(v.canvas.color, "#0e7c86")

        # Compatibilidade com a Ponteira Laser: personalizar cor mantém o Laser ativo e aplica a cor
        v.laser_btn.click()
        self.assertEqual(v.canvas.tool, TOOL_LASER)
        v.open_color_popover(3)
        v.color_popover.set_color("#2d7d63", emit=True)
        self.assertEqual(v.canvas.tool, TOOL_LASER)
        self.assertEqual(v.canvas.color, "#2d7d63")
        self.assertNotEqual(v.canvas._laser_color().name().lower(), LASER_FALLBACK_LIGHT)
        v.hide_color_popover()

        # Personalizar slot 0 e verificar restauração via botão "Padrão" no slot 3
        v.open_color_popover(0)
        v.color_popover.set_color("#6f52a3", emit=True)
        self.assertEqual(v.color_slots[0], "#6f52a3")
        v.open_color_popover(3)
        v.color_popover.reset_btn.click()
        self.assertEqual(v.color_slots[3], "orange")
        v.hide_color_popover()

        # Persistência em QSettings: nova instância restaura slots customizados automaticamente
        raw_saved = self.settings.value(COLOR_PALETTE_KEY, "", str)
        self.assertEqual(json.loads(raw_saved)[0], "#6f52a3")
        self.assertEqual(json.loads(raw_saved)[2], "#0e7c86")
        self.assertEqual(json.loads(raw_saved)[3], "orange")

        v_reloaded = DrawingView(use_opengl=False, settings=self.settings)
        try:
            for name in (theme.LIGHT, theme.DARK):
                v_reloaded.apply_theme(theme.palette(name))
                self.assertFalse(v_reloaded.context_tool_dock.custom_color_btn.icon().isNull())
            self.assertEqual(v_reloaded.color_slots[0], "#6f52a3")
            self.assertEqual(v_reloaded.color_slots[2], "#0e7c86")
            self.assertEqual(v_reloaded.color_slots[3], "orange")
            self.assertEqual(v_reloaded.canvas.color, "#6f52a3")
            v_reloaded.select_color_slot(2)
            self.assertEqual(v_reloaded.canvas.color, "#0e7c86")
        finally:
            v_reloaded.close()
            v_reloaded.deleteLater()


class ShapeRecognitionTests(unittest.TestCase):
    @staticmethod
    def _sample_poly(verts: list[tuple[float, float]], steps: int = 12, jitter: float = 1.4) -> list[tuple[float, float, float]]:
        pts: list[tuple[float, float, float]] = []
        for i in range(len(verts)):
            a, b = verts[i], verts[(i + 1) % len(verts)]
            for s in range(steps):
                t = s / steps
                j = jitter * math.sin((i * steps + s) * 1.9)
                pts.append((a[0] + t * (b[0] - a[0]) + j, a[1] + t * (b[1] - a[1]) - j, 0.7))
        pts.append((verts[0][0] + 2.5, verts[0][1] - 2.0, 0.7))
        return pts

    def test_recognize_line_and_angle_snap(self) -> None:
        pts = [(100.0 + i * 10.0, 200.0 + 2.5 * math.sin(i), 0.8) for i in range(22)]
        shape = recognize_shape(pts)
        self.assertIsInstance(shape, LineShape)
        self.assertEqual(shape.kind, "line")

        # Arraste com imã em múltiplo de 15° (ex.: ~29° -> trava em 30°)
        ang = math.radians(29.0)
        cursor = (shape.start[0] + 150.0 * math.cos(ang), shape.start[1] + 150.0 * math.sin(ang))
        dragged = shape.with_drag(cursor)
        dx = dragged.end[0] - dragged.start[0]
        dy = dragged.end[1] - dragged.start[1]
        self.assertAlmostEqual(math.degrees(math.atan2(dy, dx)), 30.0, delta=0.2)

    def test_recognize_circle_and_ellipse_with_auto_closure(self) -> None:
        # Círculo com pequena abertura (~10% do perímetro) deve fechar automaticamente
        open_circle = [
            (300.0 + 65.0 * math.cos(2.0 * math.pi * i / 50), 250.0 + 63.0 * math.sin(2.0 * math.pi * i / 50), 0.7)
            for i in range(45)
        ]
        c_shape = recognize_shape(open_circle)
        self.assertIsInstance(c_shape, EllipseShape)
        self.assertEqual(c_shape.kind, "circle")
        self.assertAlmostEqual(c_shape.rx, c_shape.ry, places=4)

        ellipse_pts = [
            (300.0 + 95.0 * math.cos(2.0 * math.pi * i / 48), 250.0 + 42.0 * math.sin(2.0 * math.pi * i / 48), 0.7)
            for i in range(47)
        ]
        e_shape = recognize_shape(ellipse_pts)
        self.assertIsInstance(e_shape, EllipseShape)
        self.assertEqual(e_shape.kind, "ellipse")
        self.assertGreater(max(e_shape.rx, e_shape.ry) / min(e_shape.rx, e_shape.ry), 1.8)

    def test_recognize_triangle_square_and_rotated_rectangle(self) -> None:
        tri = recognize_shape(self._sample_poly([(200.0, 320.0), (340.0, 320.0), (270.0, 190.0)]))
        self.assertIsInstance(tri, PolygonShape)
        self.assertEqual(tri.kind, "triangle")
        self.assertEqual(len(tri.vertices), 3)

        sq = recognize_shape(self._sample_poly([(100.0, 100.0), (210.0, 100.0), (210.0, 210.0), (100.0, 210.0)]))
        self.assertIsInstance(sq, PolygonShape)
        self.assertEqual(sq.kind, "square")

        # Retângulo rotacionado a 30°: vértices devem ser ortogonalizados a 90° exatos
        ang = math.radians(30.0)
        rot_verts = [
            (
                320.0 + lx * math.cos(ang) - ly * math.sin(ang),
                260.0 + lx * math.sin(ang) + ly * math.cos(ang),
            )
            for lx, ly in [(-80.0, -38.0), (80.0, -38.0), (80.0, 38.0), (-80.0, 38.0)]
        ]
        rect = recognize_shape(self._sample_poly(rot_verts))
        self.assertIsInstance(rect, PolygonShape)
        self.assertEqual(rect.kind, "rectangle")
        self.assertEqual(len(rect.vertices), 4)
        for i in range(4):
            a, b, c = rect.vertices[i], rect.vertices[(i + 1) % 4], rect.vertices[(i + 2) % 4]
            dot = (a[0] - b[0]) * (c[0] - b[0]) + (a[1] - b[1]) * (c[1] - b[1])
            self.assertAlmostEqual(dot, 0.0, delta=1e-3)

    def test_rejects_freehand_scribble_and_figure_eight(self) -> None:
        wave = [(100.0 + i * 7.0, 200.0 + 38.0 * math.sin(i * 0.7), 0.7) for i in range(36)]
        self.assertIsNone(recognize_shape(wave))

        fig8 = [
            (300.0 + 80.0 * math.sin(2.0 * math.pi * i / 60), 260.0 + 50.0 * math.sin(4.0 * math.pi * i / 60), 0.7)
            for i in range(60)
        ]
        self.assertIsNone(recognize_shape(fig8))

    def test_scribble_erase_detector(self) -> None:
        def _interp(verts: list[tuple[float, float]], steps: int = 4) -> list[tuple[float, float, float]]:
            pts: list[tuple[float, float, float]] = []
            for a, b in zip(verts, verts[1:]):
                for s in range(steps):
                    t = s / steps
                    pts.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), 0.7))
            pts.append((verts[-1][0], verts[-1][1], 0.7))
            return pts

        # Rabiscos deliberados (ida-volta-ida-volta-ida sobre a mesma região: >= 5 pernas / 4 inversões)
        h_zig = _interp([(100, 100), (190, 102), (105, 110), (188, 114), (102, 122), (192, 126)])
        x_scribble = _interp([(100, 100), (185, 122), (105, 104), (182, 124), (102, 120), (186, 102)])
        collinear_zig = _interp([(100, 100), (185, 100), (102, 101), (184, 101), (101, 102), (185, 102)])
        self.assertTrue(is_scribble_erase(h_zig, duration_s=0.4))
        self.assertTrue(is_scribble_erase(x_scribble, duration_s=0.5))
        self.assertTrue(is_scribble_erase(collinear_zig, duration_s=0.4))
        # Gesto lento demais não dispara
        self.assertFalse(is_scribble_erase(h_zig, duration_s=3.2))

        # Rabisco curto de apenas 3 inversões não deve apagar acidentalmente
        short_zig = _interp([(100, 100), (190, 102), (105, 110), (188, 114), (102, 122)])
        self.assertFalse(is_scribble_erase(short_zig, duration_s=0.4))

        # Escrita cursiva progressiva e símbolos ("mmm", "minimum", "eee", "8", "∞", "@") NUNCA apagam
        cursive_mmm = _interp([
            (100, 120), (104, 100), (112, 120), (118, 100), (126, 120), (132, 100), (140, 120),
        ])
        cursive_minimum = _interp([
            (100 + i * 9, 120 if i % 2 == 0 else 100) for i in range(15)
        ])
        cursive_loops = [
            (100.0 + i * 2.2 + 9.0 * math.cos(i * 0.55), 115.0 + 12.0 * math.sin(i * 0.55), 0.7)
            for i in range(55)
        ]
        digit_8 = [
            (150.0 + 14.0 * math.sin(4.0 * math.pi * i / 40), 120.0 - 22.0 * math.cos(2.0 * math.pi * i / 40), 0.7)
            for i in range(41)
        ]
        infinity = [
            (150.0 + 22.0 * math.cos(2.0 * math.pi * i / 40), 120.0 + 14.0 * math.sin(4.0 * math.pi * i / 40), 0.7)
            for i in range(41)
        ]
        at_sign = [
            (150.0 + (4.0 + 0.45 * i) * math.cos(i * 0.35), 120.0 + (4.0 + 0.45 * i) * math.sin(i * 0.35), 0.7)
            for i in range(42)
        ]
        self.assertFalse(is_scribble_erase(cursive_mmm, duration_s=0.4))
        self.assertFalse(is_scribble_erase(cursive_minimum, duration_s=0.6))
        self.assertFalse(is_scribble_erase(cursive_loops, duration_s=0.6))
        self.assertFalse(is_scribble_erase(digit_8, duration_s=0.4))
        self.assertFalse(is_scribble_erase(infinity, duration_s=0.4))
        self.assertFalse(is_scribble_erase(at_sign, duration_s=0.4))

        # Letras comuns e formas geométricas não são confundidas com rabisco de apagar
        letter_m = _interp([(100, 130), (104, 100), (120, 126), (136, 100), (140, 130)])
        letter_w = _interp([(100, 100), (110, 130), (120, 105), (130, 130), (140, 100)])
        letter_z = _interp([(100, 100), (140, 100), (100, 135), (140, 135)])
        square = _interp([(100, 100), (200, 100), (200, 200), (100, 200), (100, 100)])
        self.assertFalse(is_scribble_erase(letter_m, duration_s=0.4))
        self.assertFalse(is_scribble_erase(letter_w, duration_s=0.4))
        self.assertFalse(is_scribble_erase(letter_z, duration_s=0.4))
        self.assertFalse(is_scribble_erase(square, duration_s=0.4))

    def test_highlighter_live_path_incremental_and_consistent(self) -> None:
        from PySide6.QtGui import QImage, QPainter

        from mdnotes.drawing.items import StrokeItem

        stroke = Stroke(id="hl-live", color="#facc15", width=16.0, highlighter=True, points=[])
        item = StrokeItem(stroke, dark=False)
        pts = [
            (20.0, 40.0, 0.7),
            (60.0, 42.0, 0.7),
            (110.0, 60.0, 0.7),
            (165.0, 55.0, 0.7),
            (220.0, 80.0, 0.7),
        ]
        for x, y, p in pts:
            item.add_point(x, y, p)

        # Durante o desenho ao vivo, o caminho já alcança a ponta final sem clonar no paint()
        end_live = item._poly.currentPosition()
        self.assertAlmostEqual(end_live.x(), pts[-1][0], delta=1e-3)
        self.assertAlmostEqual(end_live.y(), pts[-1][1], delta=1e-3)
        live_el_count = item._poly.elementCount()

        # Renderizar ao vivo funciona sem erros
        img = QImage(300, 140, QImage.Format.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        item.paint(painter, None)
        painter.end()

        # Finalizar não duplica elementos na ponta e mantém o mesmo ponto final
        item.finalize()
        self.assertEqual(item._poly.elementCount(), live_el_count)
        end_final = item._poly.currentPosition()
        self.assertAlmostEqual(end_final.x(), pts[-1][0], delta=1e-3)
        self.assertAlmostEqual(end_final.y(), pts[-1][1], delta=1e-3)


if __name__ == "__main__":
    unittest.main()
