"""Testes unitários do pincel Giz (Chalk): seleção, textura, .taedraw, PDF e som dinâmico."""

from __future__ import annotations

import io
import os
import tempfile
import unittest
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QSettings
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, pdf_engine
from mdnotes.drawing.chalk import (
    CHALK_DENSITY_LEVELS,
    CHALK_MASK_SIZE,
    chalk_alpha_mask_image,
    chalk_density_level,
    chalk_texture_pixmap,
    get_chalk_noise_field,
)
from mdnotes.drawing.chalk_sound import (
    CHALK_SOUND_ENABLED_KEY,
    CHALK_SOUND_VOLUME_KEY,
    ChalkSoundEngine,
    get_chalk_loop_wav_bytes,
)
from mdnotes.drawing.items import StrokeItem
from mdnotes.drawing.view import PEN_SETTINGS_KEY, DrawingView
from mdnotes.drawing_model import (
    BRUSH_CHALK,
    BRUSH_PEN,
    PAGE_TYPE_BLANK,
    DrawingPage,
    PenSettings,
    Stroke,
    dumps_document,
    loads_document,
    new_page_id,
    new_stroke_id,
)
from mdnotes.pdf_engine import export_annotated_pdf
from mdnotes.pen_popover import PenSettingsPopover


class ChalkBrushTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._prev_lang = i18n.get_language()

    def tearDown(self) -> None:
        i18n.set_language(self._prev_lang)

    def test_chalk_mode_selection_and_i18n(self) -> None:
        popover = PenSettingsPopover()
        emitted: list[PenSettings] = []
        popover.settingsChanged.connect(emitted.append)

        i18n.set_language(i18n.LANG_EN)
        popover.retranslate_ui()
        self.assertEqual(popover.brush_pen_btn.text(), "Pen")
        self.assertEqual(popover.brush_chalk_btn.text(), "Chalk")

        i18n.set_language(i18n.LANG_PT_BR)
        popover.retranslate_ui()
        self.assertEqual(popover.brush_pen_btn.text(), "Caneta")
        self.assertEqual(popover.brush_chalk_btn.text(), "Giz")

        # Seleciona modo chalk no popover
        popover.brush_chalk_btn.click()
        self.assertTrue(popover.brush_chalk_btn.isChecked())
        self.assertFalse(popover.brush_pen_btn.isChecked())
        self.assertEqual(popover.pen_settings().brush, BRUSH_CHALK)
        self.assertTrue(emitted)
        self.assertEqual(emitted[-1].brush, BRUSH_CHALK)

        # Volta para caneta
        popover.brush_pen_btn.click()
        self.assertEqual(popover.pen_settings().brush, BRUSH_PEN)
        popover.deleteLater()

    def test_chalk_mode_in_drawing_view_and_taedraw_serialization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.Format.IniFormat)
            view = DrawingView(settings=settings)
            try:
                view.set_brush_style(BRUSH_CHALK)
                self.assertEqual(view.brush_style, BRUSH_CHALK)
                self.assertEqual(view.canvas.brush_style, BRUSH_CHALK)
                self.assertTrue(view.pen_popover.brush_chalk_btn.isChecked())

                # Persistência de brush em PenSettings no QSettings
                saved_pen = PenSettings.from_json(settings.value(PEN_SETTINGS_KEY, "", str))
                self.assertEqual(saved_pen.brush, BRUSH_CHALK)

                # Desenha um traço de giz no canvas
                view.canvas.begin_stroke(QPointF(100.0, 120.0), 0.35, timestamp=1.0)
                view.canvas.extend_stroke(QPointF(160.0, 125.0), 0.75, timestamp=1.02)
                view.canvas.extend_stroke(QPointF(240.0, 130.0), 0.95, timestamp=1.04)
                stroke = view.canvas.end_stroke()
                self.assertIsNotNone(stroke)
                assert stroke is not None
                self.assertEqual(stroke.brush, BRUSH_CHALK)
                self.assertTrue(stroke.is_chalk)
                self.assertEqual(stroke.to_dict().get("brush"), BRUSH_CHALK)

                # Serializa e recarrega o documento `.taedraw`
                raw_json = dumps_document(pages=view.canvas.export_pages())
                loaded = loads_document(raw_json)
                self.assertEqual(len(loaded.pages), 1)
                self.assertEqual(len(loaded.pages[0].strokes), 1)
                reloaded = loaded.pages[0].strokes[0]
                self.assertEqual(reloaded.brush, BRUSH_CHALK)
                self.assertTrue(reloaded.is_chalk)

                # Retrocompatibilidade: traço de caneta comum omite "brush" e recarrega como "pen"
                pen_stroke = Stroke(new_stroke_id(), "ink", 3.0, False, [(10.0, 10.0, 0.8), (40.0, 20.0, 0.8)])
                self.assertNotIn("brush", pen_stroke.to_dict())
                self.assertEqual(Stroke.from_dict(pen_stroke.to_dict()).brush, BRUSH_PEN)
            finally:
                view.cleanup()
                view.deleteLater()

    def test_chalk_noise_mask_caching_and_pressure_density_modulation(self) -> None:
        field_a = get_chalk_noise_field()
        field_b = get_chalk_noise_field()
        self.assertIs(field_a, field_b)
        self.assertEqual(len(field_a), CHALK_MASK_SIZE * CHALK_MASK_SIZE)

        low_mask = chalk_alpha_mask_image(0)
        high_mask = chalk_alpha_mask_image(CHALK_DENSITY_LEVELS - 1)
        self.assertEqual(low_mask.width(), CHALK_MASK_SIZE)
        self.assertEqual(high_mask.width(), CHALK_MASK_SIZE)

        # Pressão baixa deve produzir mais poros (menor alfa médio) que pressão alta
        def _mean_alpha_and_pores(img: QImage) -> tuple[float, int]:
            total = 0
            pores = 0
            for y in range(0, img.height(), 2):
                for x in range(0, img.width(), 2):
                    a = img.pixelColor(x, y).alpha()
                    total += a
                    if a == 0:
                        pores += 1
            count = (img.height() // 2) * (img.width() // 2)
            return total / max(1, count), pores

        low_alpha, low_pores = _mean_alpha_and_pores(low_mask)
        high_alpha, high_pores = _mean_alpha_and_pores(high_mask)
        self.assertLess(low_alpha, high_alpha)
        self.assertGreater(low_pores, high_pores)
        self.assertGreater(low_alpha, 5.0)
        self.assertGreater(high_pores, 0)  # mesmo com pressão máxima mantém micro-poros de giz

        # Cache de QPixmap por (cor, nível)
        pm1 = chalk_texture_pixmap("#ebebe8", chalk_density_level(0.5))
        pm2 = chalk_texture_pixmap("#EBEBE8", chalk_density_level(0.5))
        self.assertIs(pm1, pm2)

        # Renderiza StrokeItem de giz em um QImage e confirma pixels pintados
        chalk_stroke = Stroke(
            id=new_stroke_id(),
            color="#3f6f9f",
            width=6.0,
            highlighter=False,
            points=[(15.0, 30.0, 0.2), (65.0, 30.0, 0.5), (120.0, 30.0, 0.95)],
            brush=BRUSH_CHALK,
        )
        item = StrokeItem(chalk_stroke, dark=False)
        canvas_img = QImage(150, 60, QImage.Format.Format_ARGB32_Premultiplied)
        canvas_img.fill(0)
        painter = QPainter(canvas_img)
        item.paint(painter, None)
        painter.end()

        painted_pixels = sum(
            1
            for y in range(15, 45)
            for x in range(10, 130)
            if canvas_img.pixelColor(x, y).alpha() > 0
        )
        self.assertGreater(painted_pixels, 100)

    def test_chalk_stroke_pdf_export(self) -> None:
        if pdf_engine.fitz is None:
            self.skipTest("PyMuPDF indisponível no ambiente")
        import pymupdf as fitz

        chalk_stroke = Stroke(
            id=new_stroke_id(),
            color="blue",
            width=5.0,
            highlighter=False,
            points=[(100.0, 120.0, 0.3), (220.0, 140.0, 0.8), (340.0, 160.0, 1.0)],
            brush=BRUSH_CHALK,
        )
        page = DrawingPage(
            page_id=new_page_id(),
            type=PAGE_TYPE_BLANK,
            strokes=[chalk_stroke],
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "chalk_export.pdf"
            export_annotated_pdf([page], out_pdf, default_background="plain")
            self.assertTrue(out_pdf.is_file())
            doc = fitz.open(str(out_pdf))
            try:
                self.assertEqual(len(doc), 1)
                self.assertGreaterEqual(len(doc[0].get_images()), 1)
            finally:
                doc.close()

    def test_chalk_sound_wav_synthesis_and_dynamic_modulation(self) -> None:
        wav_a = get_chalk_loop_wav_bytes()
        wav_b = get_chalk_loop_wav_bytes()
        self.assertIs(wav_a, wav_b)
        self.assertTrue(wav_a.startswith(b"RIFF"))

        with wave.open(io.BytesIO(wav_a), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertGreater(wf.getnframes(), 10000)

        engine = ChalkSoundEngine(enabled=True, volume=80)
        # Parado -> volume 0
        self.assertEqual(engine.compute_target_volume(0.0, 1.0), 0.0)
        self.assertEqual(engine.compute_target_volume(10.0, 1.0), 0.0)

        # Velocidade e pressão modulam o volume dinamicamente
        slow_light = engine.compute_target_volume(120.0, 0.25)
        fast_light = engine.compute_target_volume(700.0, 0.25)
        fast_heavy = engine.compute_target_volume(700.0, 0.95)
        self.assertGreater(slow_light, 0.0)
        self.assertGreater(fast_light, slow_light)
        self.assertGreater(fast_heavy, fast_light)

        # Atualização de movimento e fade-out / mute imediato em modo offscreen
        engine.update_motion(600.0, 0.8)
        self.assertTrue(engine.is_active)
        self.assertGreater(engine.current_volume, 0.0)

        engine.stop()
        self.assertEqual(engine.target_volume, 0.0)
        engine.mute_immediately()
        self.assertEqual(engine.current_volume, 0.0)
        self.assertFalse(engine.is_active)

        # Desativado -> sempre silencioso
        engine.set_enabled(False)
        self.assertEqual(engine.update_motion(800.0, 1.0), 0.0)
        self.assertEqual(engine.current_volume, 0.0)
        engine.deleteLater()

    def test_chalk_sound_toggle_and_volume_persist_in_qsettings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = str(Path(tmp) / "chalk_settings.ini")
            settings1 = QSettings(ini_path, QSettings.Format.IniFormat)
            view1 = DrawingView(settings=settings1)
            try:
                # Toggle e slider no popover atualizam DrawingView, Canvas e QSettings
                view1.pen_popover.chalk_sound_toggle.setChecked(False)
                self.assertFalse(view1.chalk_sound_enabled)
                self.assertFalse(view1.canvas.chalk_sound_enabled)
                self.assertFalse(view1.pen_popover.chalk_sound_volume_slider.isEnabled())

                view1.pen_popover.chalk_sound_toggle.setChecked(True)
                self.assertTrue(view1.chalk_sound_enabled)
                self.assertTrue(view1.pen_popover.chalk_sound_volume_slider.isEnabled())

                view1.pen_popover.chalk_sound_volume_slider.setValue(42)
                self.assertEqual(view1.chalk_sound_volume, 42)
                self.assertEqual(view1.canvas.chalk_sound_volume, 42)

                # Verifica persistência direta nas chaves do QSettings
                self.assertEqual(settings1.value(CHALK_SOUND_VOLUME_KEY, type=int), 42)
                view1.set_chalk_sound_enabled(False)
                self.assertFalse(settings1.value(CHALK_SOUND_ENABLED_KEY, type=bool))
            finally:
                view1.cleanup()
                view1.deleteLater()

            # Nova instância restaura toggle=False e volume=42
            settings2 = QSettings(ini_path, QSettings.Format.IniFormat)
            view2 = DrawingView(settings=settings2)
            try:
                self.assertFalse(view2.chalk_sound_enabled)
                self.assertFalse(view2.canvas.chalk_sound_enabled)
                self.assertFalse(view2.pen_popover.chalk_sound_toggle.isChecked())
                self.assertEqual(view2.chalk_sound_volume, 42)
                self.assertEqual(view2.canvas.chalk_sound_volume, 42)
                self.assertEqual(view2.pen_popover.chalk_sound_volume_slider.value(), 42)

                # Ativa som e valida que extend_stroke / end_stroke aciona e silencia o motor de som
                view2.set_chalk_sound_enabled(True)
                view2.set_brush_style(BRUSH_CHALK)
                view2.canvas.begin_stroke(QPointF(80.0, 80.0), 0.7, timestamp=10.0)
                view2.canvas.extend_stroke(QPointF(140.0, 80.0), 0.85, timestamp=10.02)
                self.assertGreater(view2.canvas.chalk_sound_engine.target_volume, 0.0)
                view2.canvas.end_stroke()
                self.assertEqual(view2.canvas.chalk_sound_engine.target_volume, 0.0)
            finally:
                view2.cleanup()
                view2.deleteLater()


if __name__ == "__main__":
    unittest.main()
