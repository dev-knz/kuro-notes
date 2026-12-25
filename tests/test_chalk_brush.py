"""Testes unitários da ferramenta Giz (Chalk): botão próprio, popover independente, textura, .taedraw, PDF e som."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QIODevice, QPointF, QSettings
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from mdnotes import i18n, pdf_engine
from mdnotes.drawing.canvas import TOOL_CHALK, TOOL_PEN
from mdnotes.drawing.chalk import (
    CHALK_DENSITY_LEVELS,
    CHALK_MASK_SIZE,
    chalk_alpha_mask_image,
    chalk_density_level,
    chalk_texture_pixmap,
    get_chalk_noise_field,
)
from mdnotes.drawing.chalk_popover import ChalkSettingsPopover, default_chalk_settings
from mdnotes.drawing.chalk_sound import (
    CHALK_SOUND_ENABLED_KEY,
    CHALK_SOUND_VOLUME_KEY,
    DEFAULT_LOOP_START_SEC,
    ChalkSoundEngine,
    _TapAndLoopPcmDevice,
    get_chalk_audio_buffer,
    load_chalk_audio_buffer,
    resolve_chalk_wav_path,
)
from mdnotes.drawing.items import StrokeItem
from mdnotes.drawing.view import CHALK_SETTINGS_KEY, PEN_SETTINGS_KEY, DrawingView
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

    def test_pen_popover_is_clean_and_chalk_popover_has_i18n(self) -> None:
        pen_pop = PenSettingsPopover()
        self.assertFalse(hasattr(pen_pop, "brush_chalk_btn"))
        self.assertFalse(hasattr(pen_pop, "chalk_sound_toggle"))
        pen_pop.deleteLater()

        chalk_pop = ChalkSettingsPopover()
        emitted: list[PenSettings] = []
        test_clicks: list[bool] = []
        chalk_pop.settingsChanged.connect(emitted.append)
        chalk_pop.testSoundRequested.connect(lambda: test_clicks.append(True))

        i18n.set_language(i18n.LANG_EN)
        chalk_pop.retranslate_ui()
        self.assertEqual(chalk_pop._title_label.text(), "Chalk")
        self.assertEqual(chalk_pop.test_sound_btn.text(), "Test sound")

        i18n.set_language(i18n.LANG_PT_BR)
        chalk_pop.retranslate_ui()
        self.assertEqual(chalk_pop._title_label.text(), "Giz")
        self.assertEqual(chalk_pop.test_sound_btn.text(), "Testar som")

        chalk_pop.width_slider.setValue(75)  # 7.5 px
        self.assertTrue(emitted)
        self.assertEqual(emitted[-1].brush, BRUSH_CHALK)
        self.assertAlmostEqual(emitted[-1].espessura, 7.5, places=1)

        chalk_pop.test_sound_btn.click()
        self.assertEqual(len(test_clicks), 1)
        chalk_pop.deleteLater()

    def test_dedicated_chalk_toolbar_tool_and_independent_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = str(Path(tmp) / "settings.ini")
            settings1 = QSettings(ini_path, QSettings.Format.IniFormat)
            view1 = DrawingView(settings=settings1)
            try:
                # Configura Caneta com 2.4 px
                view1.pen_popover.width_slider.setValue(24)
                self.assertAlmostEqual(view1.canvas.pen_settings.espessura, 2.4, places=1)

                # Clica no botão próprio do Giz na toolbar -> ativa TOOL_CHALK
                view1.chalk_btn.click()
                self.assertEqual(view1.canvas.tool, TOOL_CHALK)
                self.assertTrue(view1.chalk_btn.isChecked())
                self.assertFalse(view1.pen_btn.isChecked())
                self.assertAlmostEqual(view1.canvas.chalk_settings.espessura, default_chalk_settings().espessura, places=1)

                # Ajusta espessura e pressão do Giz -> não altera a Caneta
                view1.chalk_popover.width_slider.setValue(80)  # 8.0 px
                view1.chalk_popover.sensitivity_slider.setValue(0)
                view1.chalk_popover.smoothing_slider.setValue(45)
                self.assertAlmostEqual(view1.canvas.chalk_settings.espessura, 8.0, places=1)
                self.assertEqual(view1.canvas.chalk_settings.sensibilidade_pressao, 0)
                self.assertAlmostEqual(view1.canvas.pen_settings.espessura, 2.4, places=1)

                # Selecionar cor mantém TOOL_CHALK ativo
                view1.select_color_slot(1)
                self.assertEqual(view1.canvas.tool, TOOL_CHALK)

                # Persistência separada no QSettings
                saved_pen = PenSettings.from_json(settings1.value(PEN_SETTINGS_KEY, "", str))
                saved_chalk = PenSettings.from_json(settings1.value(CHALK_SETTINGS_KEY, "", str))
                self.assertAlmostEqual(saved_pen.espessura, 2.4, places=1)
                self.assertAlmostEqual(saved_chalk.espessura, 8.0, places=1)
                self.assertEqual(saved_chalk.sensibilidade_pressao, 0)

                # Desenha um traço de giz no canvas (inclusive com sensibilidade 0% -> som ainda audível)
                view1.canvas.begin_stroke(QPointF(100.0, 120.0), 0.5, timestamp=1.0)
                view1.canvas.extend_stroke(QPointF(170.0, 125.0), 0.5, timestamp=1.02)
                self.assertGreater(view1.canvas.chalk_sound_engine.target_volume, 0.0)
                view1.canvas.extend_stroke(QPointF(240.0, 130.0), 0.5, timestamp=1.04)
                stroke = view1.canvas.end_stroke()
                self.assertIsNotNone(stroke)
                assert stroke is not None
                self.assertEqual(stroke.brush, BRUSH_CHALK)
                self.assertTrue(stroke.is_chalk)
                self.assertAlmostEqual(stroke.width, 8.0, places=1)
                self.assertEqual(stroke.to_dict().get("brush"), BRUSH_CHALK)

                # Serializa e recarrega o documento `.taedraw`
                raw_json = dumps_document(pages=view1.canvas.export_pages())
                loaded = loads_document(raw_json)
                self.assertEqual(len(loaded.pages), 1)
                self.assertEqual(len(loaded.pages[0].strokes), 1)
                reloaded = loaded.pages[0].strokes[0]
                self.assertEqual(reloaded.brush, BRUSH_CHALK)
                self.assertTrue(reloaded.is_chalk)

                # Retrocompatibilidade: traço de caneta comum omite "brush" e recarrega como "pen"
                view1.set_tool(TOOL_PEN)
                self.assertEqual(view1.canvas.tool, TOOL_PEN)
                pen_stroke = Stroke(new_stroke_id(), "ink", 3.0, False, [(10.0, 10.0, 0.8), (40.0, 20.0, 0.8)])
                self.assertNotIn("brush", pen_stroke.to_dict())
                self.assertEqual(Stroke.from_dict(pen_stroke.to_dict()).brush, BRUSH_PEN)
            finally:
                view1.cleanup()
                view1.deleteLater()

            # Nova instância restaura configurações independentes de Pen e Chalk
            settings2 = QSettings(ini_path, QSettings.Format.IniFormat)
            view2 = DrawingView(settings=settings2)
            try:
                self.assertAlmostEqual(view2.canvas.pen_settings.espessura, 2.4, places=1)
                self.assertAlmostEqual(view2.canvas.chalk_settings.espessura, 8.0, places=1)
                self.assertEqual(view2.canvas.chalk_settings.sensibilidade_pressao, 0)
            finally:
                view2.cleanup()
                view2.deleteLater()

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

    def test_chalk_sound_real_wav_tap_and_loop_and_dynamic_modulation(self) -> None:
        wav_path = resolve_chalk_wav_path()
        self.assertIsNotNone(wav_path)
        assert wav_path is not None
        self.assertTrue(wav_path.is_file())

        buf_a = get_chalk_audio_buffer()
        buf_b = get_chalk_audio_buffer()
        self.assertIsNotNone(buf_a)
        assert buf_a is not None
        self.assertIs(buf_a, buf_b)
        self.assertEqual(buf_a.channels, 2)
        self.assertEqual(buf_a.sample_width, 2)
        self.assertEqual(buf_a.frame_size, 4)
        self.assertEqual(buf_a.sample_rate, 44100)
        self.assertGreater(buf_a.duration_seconds, 4.0)
        self.assertAlmostEqual(buf_a.loop_start_sec, DEFAULT_LOOP_START_SEC, places=2)
        # Região de loop pula o ataque inicial (0.0s .. loop_start_sec)
        self.assertEqual(
            len(buf_a.intro_and_body_pcm) - len(buf_a.loop_body_pcm),
            buf_a.loop_start_frame * buf_a.frame_size,
        )

        # Stream começa em 0.0s (tap inicial) e, ao passar da duração do arquivo, volta para loop_start_sec
        stream = _TapAndLoopPcmDevice(buf_a)
        stream.open(QIODevice.OpenModeFlag.ReadOnly)
        self.assertFalse(stream.in_loop)
        self.assertEqual(stream.byte_position, 0)

        first_chunk = bytes(stream.read(1024))
        self.assertEqual(first_chunk, buf_a.intro_and_body_pcm[:1024])
        self.assertFalse(stream.in_loop)

        # Consome o restante da passagem inicial + um trecho do loop
        remaining_intro = len(buf_a.intro_and_body_pcm) - 1024
        _ = stream.read(remaining_intro)
        loop_chunk = bytes(stream.read(2048))
        self.assertTrue(stream.in_loop)
        self.assertGreaterEqual(stream.loop_wraps, 1)
        self.assertEqual(loop_chunk, buf_a.loop_body_pcm[:2048])

        # Ao resetar para o próximo traço, volta para 0.0s (tap inicial)
        stream.reset_to_start()
        self.assertFalse(stream.in_loop)
        self.assertEqual(stream.byte_position, 0)
        self.assertEqual(bytes(stream.read(512)), buf_a.intro_and_body_pcm[:512])
        stream.close()

        # Arquivo inexistente desativa o som silenciosamente (sem síntese procedural)
        missing = Path("/nonexistent/tae-notes/chalk_loop.wav")
        self.assertIsNone(load_chalk_audio_buffer(missing))
        missing_engine = ChalkSoundEngine(enabled=True, volume=80, wav_path=missing)
        self.assertFalse(missing_engine.has_audio_sample)
        self.assertFalse(missing_engine.start_stroke(0.8))
        self.assertEqual(missing_engine.update_motion(600.0, 0.8), 0.0)
        missing_engine.deleteLater()

        engine = ChalkSoundEngine(enabled=True, volume=80)
        self.assertTrue(engine.has_audio_sample)
        self.assertAlmostEqual(engine.loop_start_sec, DEFAULT_LOOP_START_SEC, places=2)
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

        # start_stroke e play_test_burst funcionam sem falhar em ambiente headless offscreen
        engine.start_stroke(0.75)
        self.assertTrue(engine.is_active)
        self.assertGreater(engine.current_volume, 0.0)

        engine.play_test_burst(duration_ms=100)
        self.assertEqual(engine.test_burst_count, 1)
        self.assertTrue(engine.is_active)
        self.assertGreater(engine.current_volume, 0.0)

        engine.stop()
        self.assertEqual(engine.target_volume, 0.0)
        engine.mute_immediately()
        self.assertEqual(engine.current_volume, 0.0)
        self.assertFalse(engine.is_active)

        # Desativado -> sempre silencioso durante o movimento
        engine.set_enabled(False)
        self.assertEqual(engine.update_motion(800.0, 1.0), 0.0)
        self.assertEqual(engine.current_volume, 0.0)
        engine.deleteLater()

    def test_chalk_sound_toggle_volume_and_test_button_persist_in_qsettings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = str(Path(tmp) / "chalk_settings.ini")
            settings1 = QSettings(ini_path, QSettings.Format.IniFormat)
            view1 = DrawingView(settings=settings1)
            try:
                # Toggle, slider e botão Test sound ficam no ChalkSettingsPopover
                view1.chalk_popover.chalk_sound_toggle.setChecked(False)
                self.assertFalse(view1.chalk_sound_enabled)
                self.assertFalse(view1.canvas.chalk_sound_enabled)
                self.assertFalse(view1.chalk_popover.chalk_sound_volume_slider.isEnabled())

                view1.chalk_popover.chalk_sound_toggle.setChecked(True)
                self.assertTrue(view1.chalk_sound_enabled)
                self.assertTrue(view1.chalk_popover.chalk_sound_volume_slider.isEnabled())

                view1.chalk_popover.chalk_sound_volume_slider.setValue(42)
                self.assertEqual(view1.chalk_sound_volume, 42)
                self.assertEqual(view1.canvas.chalk_sound_volume, 42)

                # Botão Test sound dispara play_test_burst() no motor de som
                view1.chalk_popover.test_sound_btn.click()
                self.assertEqual(view1.canvas.chalk_sound_engine.test_burst_count, 1)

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
                self.assertFalse(view2.chalk_popover.chalk_sound_toggle.isChecked())
                self.assertEqual(view2.chalk_sound_volume, 42)
                self.assertEqual(view2.canvas.chalk_sound_volume, 42)
                self.assertEqual(view2.chalk_popover.chalk_sound_volume_slider.value(), 42)

                # Ativa som e valida que extend_stroke / end_stroke aciona e silencia o motor de som
                view2.set_chalk_sound_enabled(True)
                view2.set_tool(TOOL_CHALK)
                view2.canvas.begin_stroke(QPointF(80.0, 80.0), 0.7, timestamp=10.0)
                view2.canvas.extend_stroke(QPointF(140.0, 80.0), 0.85, timestamp=10.02)
                self.assertGreater(view2.canvas.chalk_sound_engine.target_volume, 0.0)
                view2.canvas.end_stroke()
                self.assertEqual(view2.canvas.chalk_sound_engine.target_volume, 0.0)
            finally:
                view2.cleanup()
                view2.deleteLater()

    def test_chalk_first_selection_preload_is_non_blocking_and_cleans_up(self) -> None:
        import time
        from unittest import mock

        engine = ChalkSoundEngine(enabled=True, volume=65)
        try:
            def _slow_device():
                time.sleep(0.20)
                return None

            with (
                mock.patch.object(engine, "_is_headless_platform", return_value=False),
                mock.patch.object(engine, "_default_audio_device", side_effect=_slow_device),
            ):
                t0 = time.perf_counter()
                engine.preload()
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(elapsed_ms, 80.0)
                self.assertTrue(engine._preload_in_progress)
                # Enquanto preload roda em background, _ensure_audio_sink não bloqueia
                self.assertIsNone(engine._ensure_audio_sink())
        finally:
            engine.cleanup()
            self.assertTrue(engine._closed)

    def test_chalk_scribble_to_erase_toggle_persists_and_controls_gesture(self) -> None:
        from mdnotes import i18n

        # Paridade i18n
        for key in (
            "chalk.scribble_erase.title",
            "chalk.scribble_erase.hint",
            "chalk.scribble_erase.tooltip",
        ):
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_EN])
            self.assertIn(key, i18n.TRANSLATIONS[i18n.LANG_PT_BR])

        import time

        def _draw_zigzag_over_target(canvas) -> None:
            corners = [
                (95.0, 126.0), (185.0, 128.0), (95.0, 130.0),
                (185.0, 132.0), (95.0, 128.0), (185.0, 130.0),
                (95.0, 132.0), (185.0, 134.0), (95.0, 130.0),
            ]
            pts: list[tuple[float, float]] = []
            for i in range(len(corners) - 1):
                x0, y0 = corners[i]
                x1, y1 = corners[i + 1]
                for step in range(4):
                    t = step / 4.0
                    pts.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
            pts.append(corners[-1])
            now = time.monotonic()
            canvas.begin_stroke(QPointF(*pts[0]), 0.8, timestamp=now)
            for idx, (x, y) in enumerate(pts[1:], start=1):
                canvas.extend_stroke(QPointF(x, y), 0.8, timestamp=now + idx * 0.012)
            canvas.end_stroke()

        with tempfile.TemporaryDirectory() as tmp:
            ini = str(Path(tmp) / "chalk_scribble.ini")
            note = Path(tmp) / "quadro.taedraw"
            note.write_text(dumps_document([]), encoding="utf-8")

            s1 = QSettings(ini, QSettings.Format.IniFormat)
            view1 = DrawingView(settings=s1)
            try:
                view1.load_file(note)
                view1.set_tool(TOOL_CHALK)
                # Padrão: ativado
                self.assertTrue(view1.chalk_popover.scribble_erase_toggle.isChecked())
                self.assertTrue(view1.canvas.chalk_settings.riscar_apagar)

                # Traço alvo + rabisco em zigue-zague com giz -> apaga o traço alvo
                t0 = time.monotonic()
                view1.canvas.begin_stroke(QPointF(100.0, 130.0), 0.8, timestamp=t0)
                view1.canvas.extend_stroke(QPointF(180.0, 130.0), 0.8, timestamp=t0 + 0.05)
                view1.canvas.end_stroke()
                self.assertEqual(len(view1.canvas.strokes()), 1)

                _draw_zigzag_over_target(view1.canvas)
                self.assertEqual(len(view1.canvas.strokes()), 0)

                # Desativa o toggle no popover do giz -> rabisco desenha normalmente sem apagar
                view1.chalk_popover.scribble_erase_toggle.setChecked(False)
                self.assertFalse(view1.canvas.chalk_settings.riscar_apagar)

                t1 = time.monotonic()
                view1.canvas.begin_stroke(QPointF(100.0, 130.0), 0.8, timestamp=t1)
                view1.canvas.extend_stroke(QPointF(180.0, 130.0), 0.8, timestamp=t1 + 0.05)
                view1.canvas.end_stroke()
                self.assertEqual(len(view1.canvas.strokes()), 1)

                _draw_zigzag_over_target(view1.canvas)
                self.assertEqual(len(view1.canvas.strokes()), 2)
            finally:
                view1.cleanup()
                view1.deleteLater()

            # Persistência em QSettings ao reabrir
            s2 = QSettings(ini, QSettings.Format.IniFormat)
            view2 = DrawingView(settings=s2)
            try:
                self.assertFalse(view2.canvas.chalk_settings.riscar_apagar)
                self.assertFalse(view2.chalk_popover.scribble_erase_toggle.isChecked())
            finally:
                view2.cleanup()
                view2.deleteLater()


if __name__ == "__main__":
    unittest.main()
