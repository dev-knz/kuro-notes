"""Síntese de som suave (chime harmônico) para conclusão de ciclos do Pomodoro.

Gera um WAV PCM 16-bit 44.1kHz em memória usando apenas a biblioteca padrão
(`io`, `math`, `struct`, `wave`) e reproduz via `PySide6.QtMultimedia.QSoundEffect`,
com fallback gracioso em ambientes sem áudio ou modo `offscreen`.
"""

from __future__ import annotations

import atexit
import io
import math
import os
import struct
import tempfile
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtWidgets import QApplication

try:
    from PySide6.QtMultimedia import QSoundEffect
except Exception:  # pragma: no cover - fallback defensivo se QtMultimedia faltar
    QSoundEffect = None  # type: ignore[assignment]

POMODORO_SOUND_ENABLED_KEY = "pomodoroSoundEnabled"

SAMPLE_RATE = 44100
CHIME_DURATION_SECONDS = 1.45

# Duas notas harmônicas suaves: Dó5 (523.25 Hz) seguida de Sol5 (783.99 Hz)
_CHIME_NOTES: tuple[tuple[float, float, float], ...] = (
    (0.00, 523.25, 0.30),  # (inicio_s, freq_hz, amplitude)
    (0.34, 783.99, 0.28),
)

_CACHED_WAV_BYTES: bytes | None = None
_CACHED_WAV_PATH: Path | None = None


def synthesize_chime_wav(
    *,
    sample_rate: int = SAMPLE_RATE,
    duration_seconds: float = CHIME_DURATION_SECONDS,
) -> bytes:
    """Sintetiza um chime calmo de duas notas em formato WAV PCM 16-bit mono."""
    total_frames = max(1, int(sample_rate * duration_seconds))
    attack_s = 0.025
    end_fade_s = 0.04
    two_pi = 2.0 * math.pi

    pcm = bytearray(total_frames * 2)
    pack_into = struct.pack_into

    for i in range(total_frames):
        t = i / sample_rate
        sample = 0.0
        for start_s, freq_hz, amp in _CHIME_NOTES:
            lt = t - start_s
            if lt < 0.0:
                continue
            # Envelope suave: ataque cossenoidal + decaimento exponencial calmo
            if lt < attack_s:
                env = 0.5 * (1.0 - math.cos(math.pi * (lt / attack_s)))
            else:
                env = math.exp(-3.1 * (lt - attack_s))
            # Fundamental + 2ª e 3ª harmônicas sutis para timbre quente de sino suave
            tone = (
                math.sin(two_pi * freq_hz * lt)
                + 0.22 * math.sin(two_pi * (freq_hz * 2.0) * lt)
                + 0.05 * math.sin(two_pi * (freq_hz * 3.0) * lt)
            )
            sample += amp * env * tone

        # Fade-out suave no final do buffer para eliminar qualquer estalo/clique
        rem = duration_seconds - t
        if rem < end_fade_s:
            sample *= max(0.0, rem / end_fade_s)

        clamped = max(-0.95, min(0.95, sample))
        pack_into("<h", pcm, i * 2, int(clamped * 32767.0))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


def get_chime_wav_bytes() -> bytes:
    """Retorna o buffer WAV do chime em cache na memória."""
    global _CACHED_WAV_BYTES
    if _CACHED_WAV_BYTES is None:
        _CACHED_WAV_BYTES = synthesize_chime_wav()
    return _CACHED_WAV_BYTES


def _cleanup_cached_wav_file() -> None:
    global _CACHED_WAV_PATH
    path = _CACHED_WAV_PATH
    _CACHED_WAV_PATH = None
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


atexit.register(_cleanup_cached_wav_file)


def ensure_chime_wav_file() -> Path | None:
    """Garante o arquivo WAV temporário em disco para reprodução via QSoundEffect."""
    global _CACHED_WAV_PATH
    if _CACHED_WAV_PATH is not None and _CACHED_WAV_PATH.exists():
        return _CACHED_WAV_PATH
    try:
        fd, raw_path = tempfile.mkstemp(prefix="tae_notes_pomodoro_", suffix=".wav")
        with os.fdopen(fd, "wb") as fh:
            fh.write(get_chime_wav_bytes())
        _CACHED_WAV_PATH = Path(raw_path)
        return _CACHED_WAV_PATH
    except OSError:
        return None


class PomodoroChimePlayer(QObject):
    """Reprodutor seguro do chime suave do Pomodoro com fallback gracioso."""

    def __init__(self, parent: QObject | None = None, *, volume: float = 0.65) -> None:
        super().__init__(parent)
        self._volume = max(0.0, min(1.0, float(volume)))
        self._effect: QSoundEffect | None = None
        self._play_count: int = 0

    @property
    def play_count(self) -> int:
        return self._play_count

    def wav_bytes(self) -> bytes:
        return get_chime_wav_bytes()

    def _is_headless_platform(self) -> bool:
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return True
        app = QApplication.instance()
        if app is not None and app.platformName().lower() == "offscreen":
            return True
        return False

    def _ensure_effect(self) -> QSoundEffect | None:
        if self._effect is not None:
            return self._effect
        if QSoundEffect is None or self._is_headless_platform():
            return None
        wav_path = ensure_chime_wav_file()
        if wav_path is None:
            return None
        try:
            effect = QSoundEffect(self)
            effect.setSource(QUrl.fromLocalFile(str(wav_path)))
            effect.setLoopCount(1)
            effect.setVolume(self._volume)
            self._effect = effect
            return effect
        except Exception:
            return None

    def play(self) -> bool:
        """Toca o chime suave. Nunca levanta exceção se não houver dispositivo de áudio."""
        self._play_count += 1
        # Garante que o buffer WAV em memória é válido mesmo em modo offscreen
        _ = get_chime_wav_bytes()
        effect = self._ensure_effect()
        if effect is None:
            return False
        try:
            if effect.isPlaying():
                effect.stop()
            effect.play()
            return True
        except Exception:
            return False
