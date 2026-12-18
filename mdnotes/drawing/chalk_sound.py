"""Gerador de áudio dinâmico em memória para atrito de giz em lousa.

Sintetiza um loop PCM 16-bit mono 44.1 kHz (e WAV correspondente) de ruído rosa
filtrado por passa-banda usando apenas a biblioteca padrão do Python, e modula o
volume em tempo real conforme a velocidade do traço e a pressão da caneta, com
fade-out suave imediato ao parar ou levantar a ponta.

Suporta reprodução via `QSoundEffect` (com `loopCount` inteiro compatível com PySide6
e dispositivo padrão `QMediaDevices.defaultAudioOutput()`) e fallback automático
via `QAudioSink` em memória caso o backend de `QSoundEffect` reporte erro no Linux/PipeWire.
"""

from __future__ import annotations

import atexit
import io
import logging
import math
import os
import random
import struct
import tempfile
import wave
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QTimer, QUrl
from PySide6.QtWidgets import QApplication

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices, QSoundEffect
except Exception:  # pragma: no cover - fallback defensivo se QtMultimedia faltar
    QAudioFormat = None  # type: ignore[assignment]
    QAudioSink = None  # type: ignore[assignment]
    QMediaDevices = None  # type: ignore[assignment]
    QSoundEffect = None  # type: ignore[assignment]

_LOG = logging.getLogger(__name__)

CHALK_SOUND_ENABLED_KEY = "drawing/chalkSoundEnabled"
CHALK_SOUND_VOLUME_KEY = "drawing/chalkSoundVolume"
DEFAULT_CHALK_SOUND_ENABLED = True
DEFAULT_CHALK_SOUND_VOLUME = 65  # 0..100

SAMPLE_RATE = 44100
CHALK_LOOP_DURATION_S = 0.85
_LOOP_CROSSFADE_S = 0.06
_CHALK_AUDIO_SEED = 0x5C4A1C

MIN_AUDIBLE_SPEED_PX_S = 18.0
MAX_REFERENCE_SPEED_PX_S = 720.0
_STILLNESS_TIMEOUT_MS = 50
_ENVELOPE_TICK_MS = 16
_STOP_THRESHOLD = 0.004
_TEST_BURST_DURATION_MS = 320

_CACHED_PCM_BYTES: bytes | None = None
_CACHED_WAV_BYTES: bytes | None = None
_CACHED_WAV_PATH: Path | None = None


def _infinite_loop_count() -> int:
    """Retorna o inteiro aceito por `QSoundEffect.setLoopCount(int)` no PySide6 (`-2`)."""
    if QSoundEffect is not None:
        loop_enum = getattr(QSoundEffect, "Loop", None)
        infinite = getattr(loop_enum, "Infinite", None)
        if infinite is not None:
            return int(getattr(infinite, "value", infinite))
    return -2


def _biquad_bandpass_coeffs(sample_rate: int, center_hz: float, q: float) -> tuple[float, float, float, float, float]:
    """Coeficientes normalizados (b0, b1, b2, a1, a2) de um filtro passa-banda biquad."""
    w0 = 2.0 * math.pi * center_hz / float(sample_rate)
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * max(q, 0.1))
    a0 = 1.0 + alpha
    b0 = alpha / a0
    b1 = 0.0
    b2 = -alpha / a0
    a1 = (-2.0 * cos_w0) / a0
    a2 = (1.0 - alpha) / a0
    return b0, b1, b2, a1, a2


def synthesize_chalk_loop_pcm(
    *,
    sample_rate: int = SAMPLE_RATE,
    duration_seconds: float = CHALK_LOOP_DURATION_S,
) -> bytes:
    """Sintetiza PCM 16-bit mono de ruído rosa + passa-banda com crossfade sem emenda."""
    loop_frames = max(64, int(sample_rate * duration_seconds))
    fade_frames = min(loop_frames // 4, max(16, int(sample_rate * _LOOP_CROSSFADE_S)))
    total_frames = loop_frames + fade_frames

    rng = random.Random(_CHALK_AUDIO_SEED)

    # Dois filtros passa-banda paralelos: corpo principal do giz (~1.85 kHz) e granulação fina (~3.85 kHz)
    b0_a, _b1_a, b2_a, a1_a, a2_a = _biquad_bandpass_coeffs(sample_rate, 1850.0, 0.85)
    b0_b, _b1_b, b2_b, a1_b, a2_b = _biquad_bandpass_coeffs(sample_rate, 3850.0, 1.35)

    # Estado do filtro de ruído rosa (Paul Kellet)
    p0 = p1 = p2 = p3 = p4 = p5 = p6 = 0.0
    # Estado dos biquads
    xa1 = xa2 = ya1 = ya2 = 0.0
    xb1 = xb2 = yb1 = yb2 = 0.0

    raw = [0.0] * total_frames
    two_pi = 2.0 * math.pi
    inv_sr = 1.0 / float(sample_rate)

    for i in range(total_frames):
        white = rng.uniform(-1.0, 1.0)
        p0 = 0.99886 * p0 + white * 0.0555179
        p1 = 0.99332 * p1 + white * 0.0750759
        p2 = 0.96900 * p2 + white * 0.1538520
        p3 = 0.86650 * p3 + white * 0.3104856
        p4 = 0.55000 * p4 + white * 0.5329522
        p5 = -0.7616 * p5 - white * 0.0168980
        pink = (p0 + p1 + p2 + p3 + p4 + p5 + p6 + white * 0.5362) * 0.11
        p6 = white * 0.115926

        # Passa-banda A (atrito mineral médio)
        ya = b0_a * pink + b2_a * xa2 - a1_a * ya1 - a2_a * ya2
        xa2, xa1 = xa1, pink
        ya2, ya1 = ya1, ya

        # Passa-banda B (grão seco de alta frequência)
        yb = b0_b * pink + b2_b * xb2 - a1_b * yb1 - a2_b * yb2
        xb2, xb1 = xb1, pink
        yb2, yb1 = yb1, yb

        # Micro-modulação orgânica da porosidade da lousa
        t = i * inv_sr
        grain_mod = 0.84 + 0.10 * math.sin(two_pi * 23.0 * t) + 0.06 * math.sin(two_pi * 59.0 * t + 0.9)
        raw[i] = (ya * 1.45 + yb * 0.72) * grain_mod

    # Crossfade equal-power da cauda extra sobre o início do loop para eliminar qualquer clique
    samples = raw[:loop_frames]
    half_pi = 0.5 * math.pi
    for i in range(fade_frames):
        frac = i / float(fade_frames)
        w_in = math.sin(half_pi * frac)
        w_out = math.cos(half_pi * frac)
        samples[i] = samples[i] * w_in + raw[loop_frames + i] * w_out

    # Normalização suave com bom nível audível sem clipping
    peak = max((abs(s) for s in samples), default=1.0)
    gain = 0.85 / peak if peak > 1e-6 else 1.0

    pcm = bytearray(loop_frames * 2)
    pack_into = struct.pack_into
    for i, s in enumerate(samples):
        clamped = max(-0.96, min(0.96, s * gain))
        pack_into("<h", pcm, i * 2, int(clamped * 32767.0))
    return bytes(pcm)


def get_chalk_loop_pcm_bytes() -> bytes:
    """Retorna o buffer PCM 16-bit mono do giz em cache na memória."""
    global _CACHED_PCM_BYTES
    if _CACHED_PCM_BYTES is None:
        _CACHED_PCM_BYTES = synthesize_chalk_loop_pcm()
    return _CACHED_PCM_BYTES


def synthesize_chalk_loop_wav(
    *,
    sample_rate: int = SAMPLE_RATE,
    duration_seconds: float = CHALK_LOOP_DURATION_S,
) -> bytes:
    """Sintetiza um loop WAV curto de ruído rosa + passa-banda com crossfade sem emenda."""
    pcm = (
        get_chalk_loop_pcm_bytes()
        if (sample_rate == SAMPLE_RATE and duration_seconds == CHALK_LOOP_DURATION_S)
        else synthesize_chalk_loop_pcm(sample_rate=sample_rate, duration_seconds=duration_seconds)
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def get_chalk_loop_wav_bytes() -> bytes:
    """Retorna o buffer WAV de giz em cache na memória (gerado uma única vez)."""
    global _CACHED_WAV_BYTES
    if _CACHED_WAV_BYTES is None:
        _CACHED_WAV_BYTES = synthesize_chalk_loop_wav()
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


def ensure_chalk_wav_file() -> Path | None:
    """Materializa o WAV em arquivo temporário mantido vivo até o encerramento do app."""
    global _CACHED_WAV_PATH
    if _CACHED_WAV_PATH is not None and _CACHED_WAV_PATH.exists():
        return _CACHED_WAV_PATH
    try:
        fd, raw_path = tempfile.mkstemp(prefix="tae_notes_chalk_", suffix=".wav")
        with os.fdopen(fd, "wb") as fh:
            fh.write(get_chalk_loop_wav_bytes())
        _CACHED_WAV_PATH = Path(raw_path)
        return _CACHED_WAV_PATH
    except OSError as exc:
        _LOG.warning("Chalk audio: failed to create temporary WAV file: %s", exc)
        return None


def normalize_chalk_sound_volume(value: object, *, fallback: int = DEFAULT_CHALK_SOUND_VOLUME) -> int:
    """Normaliza o volume percentual do som de giz em [0, 100]."""
    if value is None or isinstance(value, bool):
        return fallback
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num):
        return fallback
    return max(0, min(100, int(round(num))))


class _LoopingPcmDevice(QIODevice):
    """Dispositivo QIODevice em memória que repete o buffer PCM infinitamente para `QAudioSink`."""

    def __init__(self, pcm_bytes: bytes, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._data = pcm_bytes
        self._pos = 0

    def isSequential(self) -> bool:
        return True

    def bytesAvailable(self) -> int:
        return len(self._data) + super().bytesAvailable()

    def readData(self, maxlen: int) -> bytes:
        if not self._data or maxlen <= 0:
            return b""
        n = len(self._data)
        out = bytearray()
        remaining = maxlen
        while remaining > 0:
            chunk = self._data[self._pos : self._pos + remaining]
            out.extend(chunk)
            read_len = len(chunk)
            self._pos = (self._pos + read_len) % n
            remaining -= read_len
        return bytes(out)

    def writeData(self, _data) -> int:
        return -1


class ChalkSoundEngine(QObject):
    """Controlador de áudio em tempo real do giz modulado por velocidade e pressão."""

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        enabled: bool = DEFAULT_CHALK_SOUND_ENABLED,
        volume: int = DEFAULT_CHALK_SOUND_VOLUME,
    ) -> None:
        super().__init__(parent)
        self._enabled = bool(enabled)
        self._volume = normalize_chalk_sound_volume(volume)
        self._effect: QSoundEffect | None = None
        self._effect_failed: bool = False
        self._audio_sink: QAudioSink | None = None
        self._pcm_device: _LoopingPcmDevice | None = None
        self._sink_playing: bool = False
        self._sink_failed: bool = False
        self._current_volume: float = 0.0
        self._target_volume: float = 0.0
        self._active: bool = False
        self._test_burst_count: int = 0

        self._stillness_timer = QTimer(self)
        self._stillness_timer.setSingleShot(True)
        self._stillness_timer.setInterval(_STILLNESS_TIMEOUT_MS)
        self._stillness_timer.timeout.connect(self._on_stillness_timeout)

        self._envelope_timer = QTimer(self)
        self._envelope_timer.setInterval(_ENVELOPE_TICK_MS)
        self._envelope_timer.timeout.connect(self._tick_envelope)

        self._test_burst_timer = QTimer(self)
        self._test_burst_timer.setSingleShot(True)
        self._test_burst_timer.timeout.connect(self.stop)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def volume(self) -> int:
        return self._volume

    @property
    def master_gain(self) -> float:
        return self._volume / 100.0

    @property
    def current_volume(self) -> float:
        return self._current_volume

    @property
    def target_volume(self) -> float:
        return self._target_volume

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def test_burst_count(self) -> int:
        return self._test_burst_count

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self.mute_immediately()

    def set_volume(self, volume: int) -> None:
        self._volume = normalize_chalk_sound_volume(volume)
        if self._volume <= 0:
            self.mute_immediately()

    def _is_headless_platform(self) -> bool:
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return True
        app = QApplication.instance()
        if app is not None and app.platformName().lower() == "offscreen":
            return True
        return False

    def preload(self) -> None:
        """Pré-carrega o buffer WAV e inicializa o backend de áudio sem travar em modo offscreen."""
        _ = get_chalk_loop_wav_bytes()
        if not self._is_headless_platform():
            self._ensure_backend()

    def _default_audio_device(self):
        if QMediaDevices is None:
            return None
        try:
            dev = QMediaDevices.defaultAudioOutput()
            if dev is not None and not dev.isNull():
                return dev
            outputs = QMediaDevices.audioOutputs()
            if outputs:
                return outputs[0]
        except Exception as exc:
            _LOG.warning("Chalk audio: failed to query audio output devices: %s", exc)
        return None

    def _ensure_effect(self) -> QSoundEffect | None:
        if self._effect_failed:
            return None
        if self._effect is not None:
            if self._effect.status() == QSoundEffect.Status.Error:
                _LOG.warning("Chalk audio: QSoundEffect entered Error status; switching to QAudioSink fallback.")
                self._effect_failed = True
                self._effect = None
                return None
            return self._effect
        if QSoundEffect is None or self._is_headless_platform():
            return None
        wav_path = ensure_chalk_wav_file()
        if wav_path is None:
            self._effect_failed = True
            return None
        try:
            effect = QSoundEffect(self)
            device = self._default_audio_device()
            if device is not None:
                effect.setAudioDevice(device)
            effect.setSource(QUrl.fromLocalFile(str(wav_path)))
            effect.setLoopCount(_infinite_loop_count())
            effect.setVolume(0.0)
            if effect.status() == QSoundEffect.Status.Error:
                _LOG.warning("Chalk audio: QSoundEffect failed to load %s; falling back to QAudioSink.", wav_path)
                self._effect_failed = True
                return None
            self._effect = effect
            return effect
        except Exception as exc:
            _LOG.warning("Chalk audio: QSoundEffect initialization failed (%s); falling back to QAudioSink.", exc)
            self._effect_failed = True
            return None

    def _ensure_audio_sink(self) -> QAudioSink | None:
        if self._sink_failed:
            return None
        if self._audio_sink is not None:
            return self._audio_sink
        if QAudioSink is None or QAudioFormat is None or self._is_headless_platform():
            return None
        device = self._default_audio_device()
        if device is None:
            _LOG.warning("Chalk audio: no audio output device available for QAudioSink.")
            self._sink_failed = True
            return None
        try:
            fmt = QAudioFormat()
            fmt.setSampleRate(SAMPLE_RATE)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(fmt):
                _LOG.warning("Chalk audio: default audio device does not support 44100 Hz mono Int16.")
                self._sink_failed = True
                return None
            sink = QAudioSink(device, fmt, self)
            sink.setVolume(0.0)
            pcm_dev = _LoopingPcmDevice(get_chalk_loop_pcm_bytes(), self)
            pcm_dev.open(QIODevice.OpenModeFlag.ReadOnly)
            self._audio_sink = sink
            self._pcm_device = pcm_dev
            return sink
        except Exception as exc:
            _LOG.warning("Chalk audio: QAudioSink initialization failed: %s", exc)
            self._sink_failed = True
            return None

    def _ensure_backend(self) -> None:
        if self._ensure_effect() is None:
            self._ensure_audio_sink()

    def compute_target_volume(self, speed_px_s: float, pressure: float) -> float:
        """Calcula o ganho alvo em [0.0, 1.0] a partir da velocidade (px/s) e pressão [0, 1]."""
        if not self._enabled or self._volume <= 0:
            return 0.0
        speed = max(0.0, float(speed_px_s))
        if speed < MIN_AUDIBLE_SPEED_PX_S:
            return 0.0
        span = max(MAX_REFERENCE_SPEED_PX_S - MIN_AUDIBLE_SPEED_PX_S, 1.0)
        speed_norm = min(1.0, (speed - MIN_AUDIBLE_SPEED_PX_S) / span)
        speed_factor = speed_norm ** 0.55
        p = max(0.0, min(1.0, float(pressure)))
        pressure_factor = 0.35 + 0.65 * p
        return max(0.0, min(1.0, self.master_gain * speed_factor * pressure_factor))

    def update_motion(self, speed_px_s: float, pressure: float) -> float:
        """Atualiza o som em tempo real durante o movimento da caneta/mouse."""
        self._test_burst_timer.stop()
        target = self.compute_target_volume(speed_px_s, pressure)
        self._target_volume = target
        if target > _STOP_THRESHOLD:
            # Garante buffer WAV válido em memória mesmo em offscreen
            _ = get_chalk_loop_wav_bytes()
            self._active = True
            # Resposta imediata ao iniciar movimento (evita atraso perceptível no primeiro risco)
            if self._current_volume < target:
                self._current_volume = 0.62 * target + 0.38 * self._current_volume
            self._apply_backend_volume(self._current_volume, start_if_needed=True)
            self._stillness_timer.start()
            if not self._envelope_timer.isActive():
                self._envelope_timer.start()
        else:
            # Velocidade abaixo do limiar audível: inicia fade-out suave imediato
            self._stillness_timer.stop()
            if self._active and not self._envelope_timer.isActive():
                self._envelope_timer.start()
        return self._target_volume

    def play_test_burst(self, *, duration_ms: int = _TEST_BURST_DURATION_MS) -> bool:
        """Toca um breve risco de teste de giz no volume atual para validação imediata do áudio."""
        self._test_burst_count += 1
        _ = get_chalk_loop_wav_bytes()
        gain = self.master_gain if self._volume > 0 else 0.35
        self._stillness_timer.stop()
        self._active = True
        self._target_volume = gain
        self._current_volume = gain
        played = self._apply_backend_volume(self._current_volume, start_if_needed=True)
        if not self._envelope_timer.isActive():
            self._envelope_timer.start()
        self._test_burst_timer.start(max(60, int(duration_ms)))
        return played

    def stop(self) -> None:
        """Inicia fade-out suave imediato quando a caneta levanta ou para."""
        self._stillness_timer.stop()
        self._test_burst_timer.stop()
        self._target_volume = 0.0
        if self._current_volume <= _STOP_THRESHOLD:
            self.mute_immediately()
            return
        if not self._envelope_timer.isActive():
            self._envelope_timer.start()

    def mute_immediately(self) -> None:
        """Silencia instantaneamente e para os timers e backend de áudio."""
        self._stillness_timer.stop()
        self._envelope_timer.stop()
        self._test_burst_timer.stop()
        self._target_volume = 0.0
        self._current_volume = 0.0
        self._active = False
        effect = self._effect
        if effect is not None:
            try:
                effect.setVolume(0.0)
                if effect.isPlaying():
                    effect.stop()
            except Exception:
                pass
        sink = self._audio_sink
        if sink is not None and self._sink_playing:
            try:
                sink.setVolume(0.0)
                sink.stop()
            except Exception:
                pass
            self._sink_playing = False

    def _on_stillness_timeout(self) -> None:
        self.stop()

    def _tick_envelope(self) -> None:
        if self._target_volume > self._current_volume:
            self._current_volume += (self._target_volume - self._current_volume) * 0.48
        else:
            # Fade-out rápido e suave (~60-80ms até silêncio total)
            self._current_volume = self._target_volume + (self._current_volume - self._target_volume) * 0.42

        if self._target_volume <= _STOP_THRESHOLD and self._current_volume <= _STOP_THRESHOLD:
            self.mute_immediately()
            return
        self._apply_backend_volume(self._current_volume, start_if_needed=self._target_volume > _STOP_THRESHOLD)

    def _apply_backend_volume(self, volume: float, *, start_if_needed: bool) -> bool:
        clamped = max(0.0, min(1.0, float(volume)))
        effect = self._ensure_effect()
        if effect is not None:
            try:
                effect.setVolume(clamped)
                if start_if_needed and clamped > _STOP_THRESHOLD and not effect.isPlaying():
                    effect.play()
                return True
            except Exception as exc:
                _LOG.warning("Chalk audio: QSoundEffect playback error (%s); falling back to QAudioSink.", exc)
                self._effect_failed = True
                self._effect = None

        sink = self._ensure_audio_sink()
        if sink is not None and self._pcm_device is not None:
            try:
                sink.setVolume(clamped)
                if start_if_needed and clamped > _STOP_THRESHOLD and not self._sink_playing:
                    sink.start(self._pcm_device)
                    self._sink_playing = True
                return True
            except Exception as exc:
                _LOG.warning("Chalk audio: QAudioSink playback error: %s", exc)
                self._sink_failed = True
        return False
