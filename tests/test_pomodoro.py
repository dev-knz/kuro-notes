"""Testes do aviso sonoro suave do Pomodoro, persistência e alerta visual."""

from __future__ import annotations

import io
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication, QWidget

from mdnotes import theme
from mdnotes.pomodoro_sound import (
    CHIME_DURATION_SECONDS,
    POMODORO_SOUND_ENABLED_KEY,
    SAMPLE_RATE,
    PomodoroChimePlayer,
    synthesize_chime_wav,
)
from mdnotes.right_sidebar import MODE_FOCUS, MODE_SHORT_BREAK, RightSidebar
from mdnotes.settings_dialog import SettingsDialog


class PomodoroSoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ini = Path(self._tmp.name) / "pomodoro.ini"
        self.settings = QSettings(str(self.ini), QSettings.Format.IniFormat)
        self.settings.clear()

    def tearDown(self) -> None:
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self._tmp.cleanup()

    def test_synthesize_chime_wav_produces_valid_pcm_header_and_duration(self) -> None:
        wav_bytes = synthesize_chime_wav()
        self.assertGreater(len(wav_bytes), 44)
        self.assertEqual(wav_bytes[:4], b"RIFF")
        self.assertEqual(wav_bytes[8:12], b"WAVE")

        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), SAMPLE_RATE)
            nframes = wf.getnframes()
            duration = nframes / float(wf.getframerate())
            self.assertAlmostEqual(duration, CHIME_DURATION_SECONDS, delta=0.05)

            frames = wf.readframes(nframes)
            samples = struct.unpack(f"<{nframes}h", frames)
            # Sem estalos no início/fim e amplitude audível moderada
            self.assertLess(abs(samples[0]), 64)
            self.assertLess(abs(samples[-1]), 64)
            self.assertGreater(max(abs(s) for s in samples), 3000)

    def test_chime_player_graceful_in_offscreen_environment(self) -> None:
        player = PomodoroChimePlayer()
        # Não deve levantar exceção em ambiente offscreen / sem dispositivo de áudio
        player.play()
        self.assertEqual(player.play_count, 1)
        self.assertEqual(player.wav_bytes()[:4], b"RIFF")

    def test_timer_completion_plays_chime_even_when_collapsed_and_hidden(self) -> None:
        now = [100.0]
        player = PomodoroChimePlayer()
        sidebar = RightSidebar(
            settings=self.settings,
            monotonic=lambda: now[0],
            chime_player=player,
        )
        sidebar.set_pomodoro_collapsed(True)
        sidebar.hide()
        self.assertTrue(sidebar.is_pomodoro_collapsed)
        self.assertTrue(sidebar.isHidden())

        finished: list[tuple[str, int]] = []
        sidebar.pomodoroPhaseFinished.connect(lambda mode, cycles: finished.append((mode, cycles)))

        # Inicia ciclo de foco e avança o relógio até zerar
        sidebar.set_pomodoro_mode(MODE_FOCUS)
        sidebar.start_pomodoro()
        now[0] += sidebar.remaining_seconds + 1.0
        sidebar._on_tick()

        self.assertEqual(finished, [(MODE_FOCUS, 1)])
        self.assertEqual(player.play_count, 1)

        # Também dispara ao finalizar uma pausa curta
        self.assertEqual(sidebar.pomodoro_mode, MODE_SHORT_BREAK)
        sidebar.start_pomodoro()
        now[0] += sidebar.remaining_seconds + 1.0
        sidebar._on_tick()

        self.assertEqual(finished[-1], (MODE_SHORT_BREAK, 1))
        self.assertEqual(player.play_count, 2)
        sidebar.close()

    def test_sound_preference_persists_and_respects_mute_and_settings_controls(self) -> None:
        now = [200.0]
        player = PomodoroChimePlayer()
        sidebar = RightSidebar(
            settings=self.settings,
            monotonic=lambda: now[0],
            chime_player=player,
        )
        self.assertTrue(sidebar.is_pomodoro_sound_enabled)

        # Desativa via botão rápido no cabeçalho do Pomodoro
        sidebar.sound_toggle_btn.click()
        self.assertFalse(sidebar.is_pomodoro_sound_enabled)
        self.assertFalse(self.settings.value(POMODORO_SOUND_ENABLED_KEY, True, bool))

        # Ao zerar com som desativado, não toca o chime
        sidebar.start_pomodoro()
        now[0] += sidebar.remaining_seconds + 1.0
        sidebar._on_tick()
        self.assertEqual(player.play_count, 0)

        # Nova instância restaura a preferência desativada do QSettings
        sidebar2 = RightSidebar(settings=self.settings, chime_player=player)
        self.assertFalse(sidebar2.is_pomodoro_sound_enabled)

        # SettingsDialog sincroniza toggle e botão "Testar som"
        host = QWidget()
        host.resize(800, 600)
        overlay = SettingsDialog(
            host,
            theme_name=theme.LIGHT,
            pomodoro_sound_enabled=sidebar2.is_pomodoro_sound_enabled,
        )
        overlay.pomodoroSoundToggled.connect(sidebar2.set_pomodoro_sound_enabled)
        overlay.pomodoroSoundTestRequested.connect(sidebar2.play_pomodoro_chime)

        self.assertFalse(overlay.pomodoro_sound_toggle.isChecked())
        overlay.pomodoro_sound_toggle.setChecked(True)
        self.assertTrue(sidebar2.is_pomodoro_sound_enabled)
        self.assertTrue(self.settings.value(POMODORO_SOUND_ENABLED_KEY, False, bool))

        overlay.test_pomodoro_sound_btn.click()
        self.assertEqual(player.play_count, 1)

        overlay.cleanup()
        host.close()
        sidebar.close()
        sidebar2.close()

    def test_main_window_shows_visual_alert_when_pomodoro_finishes_collapsed(self) -> None:
        from unittest import mock

        from mdnotes.window import MainWindow
        from tests.test_document_tabs import _StubTabEditor

        with mock.patch("mdnotes.window.EditorView", _StubTabEditor):
            win = MainWindow(settings=self.settings)
        win.resize(1100, 720)
        win.show()
        self.app.processEvents()

        # Recolhe a barra lateral direita (onde fica o Pomodoro)
        win._set_right_sidebar_visible(False)
        self.assertTrue(win.right_sidebar.isHidden())
        self.assertFalse(bool(win.right_toggle_btn.property("pomodoroAlert")))

        # Dispara conclusão de fase de foco
        win.right_sidebar.pomodoroPhaseFinished.emit(MODE_FOCUS, 1)
        self.app.processEvents()

        self.assertTrue(bool(win.right_toggle_btn.property("pomodoroAlert")))
        self.assertIn("Pomodoro concluído", win.statusBar().currentMessage())

        # Abrir a barra lateral direita limpa o badge de alerta
        win._set_right_sidebar_visible(True)
        self.app.processEvents()
        self.assertFalse(bool(win.right_toggle_btn.property("pomodoroAlert")))

        win.close()
        win.deleteLater()


if __name__ == "__main__":
    unittest.main()
