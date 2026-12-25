"""Reprodutor de áudio dinâmico de giz baseado no sample real `assets/chalk_loop.wav`.

Carrega `assets/chalk_loop.wav` (PCM 16-bit mono 44.1 kHz) em memória com suporte a:
- Ataque inicial (tap) a partir de `0.0s` no início de cada traço;
- Loop contínuo a partir de `loop_start_sec` (padrão `0.35s`) quando o traço excede
  a duração do arquivo (~4.84s), sem repetir a batida inicial;
- Crossfade equal-power curto (~25 ms) no ponto de loop em memória para emenda sem estalos;
- Modulação de volume em tempo real por velocidade e pressão via `QAudioSink`,
  com fade-out suave e reset para `0.0s` ao levantar a ponta.

Caso `assets/chalk_loop.wav` não seja encontrado, desativa o som silenciosamente com
aviso no log (sem síntese procedural de ruído).
"""

from __future__ import annotations

import array
import importlib.resources as importlib_resources
import io
import logging
import math
import os
import sys
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
except Exception:  # pragma: no cover - fallback defensivo se QtMultimedia faltar
    QAudioFormat = None  # type: ignore[assignment]
    QAudioSink = None  # type: ignore[assignment]
    QMediaDevices = None  # type: ignore[assignment]

_LOG = logging.getLogger(__name__)

CHALK_SOUND_ENABLED_KEY = "drawing/chalkSoundEnabled"
CHALK_SOUND_VOLUME_KEY = "drawing/chalkSoundVolume"
DEFAULT_CHALK_SOUND_ENABLED = True
DEFAULT_CHALK_SOUND_VOLUME = 65  # 0..100

SAMPLE_RATE = 44100
DEFAULT_LOOP_START_SEC = 0.35
LOOP_CROSSFADE_SEC = 0.025  # 25 ms equal-power crossfade na emenda do loop

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_PACKAGE_DIR = Path(__file__).resolve().parent.parent
EXTERNAL_CHALK_WAV_PATH = _PROJECT_ROOT / "assets" / "chalk_loop.wav"

MIN_AUDIBLE_SPEED_PX_S = 18.0
MAX_REFERENCE_SPEED_PX_S = 720.0
_STILLNESS_TIMEOUT_MS = 55
_TAP_HOLD_TIMEOUT_MS = 110
_ENVELOPE_TICK_MS = 16
_STOP_THRESHOLD = 0.004
_TEST_BURST_DURATION_MS = 450


@dataclass(frozen=True)
class ChalkAudioBuffer:
    """Buffer PCM em memória pronto para reprodução Tap (0.0s) + Loop (`loop_start_sec`)."""

    sample_rate: int
    channels: int
    sample_width: int
    loop_start_sec: float
    loop_start_frame: int
    intro_and_body_pcm: bytes
    loop_body_pcm: bytes

    @property
    def frame_size(self) -> int:
        return self.channels * self.sample_width

    @property
    def total_intro_frames(self) -> int:
        return len(self.intro_and_body_pcm) // max(1, self.frame_size)

    @property
    def loop_frames(self) -> int:
        return len(self.loop_body_pcm) // max(1, self.frame_size)

    @property
    def duration_seconds(self) -> float:
        return self.total_intro_frames / float(max(1, self.sample_rate))


_CACHED_AUDIO_BUFFER: ChalkAudioBuffer | None = None
_AUDIO_BUFFER_LOADED: bool = False
_AUDIO_BUFFER_LOCK = threading.Lock()


def resolve_chalk_wav_path() -> Path | None:
    """Localiza `assets/chalk_loop.wav` em ambiente de desenvolvimento ou empacotado."""
    candidates: list[Path] = [
        EXTERNAL_CHALK_WAV_PATH,
        _PACKAGE_DIR / "assets" / "chalk_loop.wav",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.extend(
            [
                base / "assets" / "chalk_loop.wav",
                base / "mdnotes" / "assets" / "chalk_loop.wav",
            ]
        )
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _read_chalk_wav_bytes(wav_path: Path | None = None) -> bytes | None:
    if wav_path is not None:
        return wav_path.read_bytes() if wav_path.is_file() else None
    resolved = resolve_chalk_wav_path()
    if resolved is not None:
        return resolved.read_bytes()
    try:
        res = importlib_resources.files("mdnotes").joinpath("assets", "chalk_loop.wav")
        if res.is_file():
            return res.read_bytes()
    except Exception:
        pass
    return None


def _scale_pcm16_array(samples: array.array, gain: float) -> bytes:
    """Escala um `array('h')` in-place somente se `gain != 1.0` e retorna bytes little-endian."""
    if abs(gain - 1.0) > 1e-4:
        limit = int(0.96 * 32767.0)
        for i, v in enumerate(samples):
            scaled = int(v * gain)
            if scaled > limit:
                scaled = limit
            elif scaled < -limit:
                scaled = -limit
            samples[i] = scaled
    if sys.byteorder != "little":
        out = array.array("h", samples)
        out.byteswap()
        return out.tobytes()
    return samples.tobytes()


def load_chalk_audio_buffer(
    wav_path: Path | None = None,
    *,
    loop_start_sec: float = DEFAULT_LOOP_START_SEC,
) -> ChalkAudioBuffer | None:
    """Carrega `assets/chalk_loop.wav` e prepara os trechos de ataque (0.0s) e loop com crossfade."""
    try:
        raw_wav = _read_chalk_wav_bytes(wav_path)
    except OSError as exc:
        _LOG.warning("Chalk audio disabled: failed to read chalk_loop.wav (%s).", exc)
        return None

    if not raw_wav:
        _LOG.warning("Chalk audio disabled: assets/chalk_loop.wav not found.")
        return None

    try:
        with wave.open(io.BytesIO(raw_wav), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            nframes = wf.getnframes()
            if channels not in (1, 2) or sampwidth != 2 or nframes < 256:
                _LOG.warning(
                    "Chalk audio disabled: unsupported WAV format (ch=%s, sw=%s, sr=%s, frames=%s).",
                    channels,
                    sampwidth,
                    sample_rate,
                    nframes,
                )
                return None
            raw_pcm = wf.readframes(nframes)
    except Exception as exc:
        _LOG.warning("Chalk audio disabled: invalid WAV file (%s).", exc)
        return None

    samples = array.array("h")
    samples.frombytes(raw_pcm[: (len(raw_pcm) // 2) * 2])
    if sys.byteorder != "little":
        samples.byteswap()

    actual_frames = len(samples) // channels
    if actual_frames < 256:
        _LOG.warning("Chalk audio disabled: truncated WAV data (frames=%s).", actual_frames)
        return None

    # Define ponto de retorno do loop (ex.: 0.35s) após o ataque inicial (tap)
    req_loop_start = max(0.0, float(loop_start_sec))
    max_loop_start = max(0, actual_frames - 256)
    loop_start_frame = min(max_loop_start, int(round(req_loop_start * sample_rate)))

    # Crossfade equal-power curto (~25 ms) entre a cauda final e o início da região de loop
    remaining_after_loop = actual_frames - loop_start_frame
    fade_frames = min(
        remaining_after_loop // 6,
        max(32, int(round(sample_rate * LOOP_CROSSFADE_SEC))),
    )
    loop_end_frame = actual_frames - fade_frames
    if loop_end_frame <= loop_start_frame + fade_frames:
        fade_frames = 0
        loop_end_frame = actual_frames

    loop_start_sample = loop_start_frame * channels
    loop_end_sample = loop_end_frame * channels

    # Passagem inicial (0.0s .. loop_end_frame): preserva intacta a batida inicial (tap)
    intro_and_body = samples[:loop_end_sample]

    # Região de loop (loop_start_frame .. loop_end_frame): mistura a cauda final nos primeiros `fade_frames`
    loop_body = samples[loop_start_sample:loop_end_sample]
    if fade_frames > 0:
        half_pi = 0.5 * math.pi
        for i in range(fade_frames):
            frac = i / float(fade_frames)
            w_in = math.sin(half_pi * frac)
            w_out = math.cos(half_pi * frac)
            base_idx = i * channels
            tail_idx = (loop_end_frame + i) * channels
            for ch in range(channels):
                mixed = int(loop_body[base_idx + ch] * w_in + samples[tail_idx + ch] * w_out)
                loop_body[base_idx + ch] = max(-32767, min(32767, mixed))

    # Normalização suave para manter o sample audível com margem dinâmica limpa
    hi = max(intro_and_body) if intro_and_body else 0
    lo = min(intro_and_body) if intro_and_body else 0
    peak = max(abs(hi), abs(lo)) / 32767.0
    gain = (0.78 / peak) if (1e-6 < peak < 0.72) else 1.0

    return ChalkAudioBuffer(
        sample_rate=sample_rate,
        channels=channels,
        sample_width=sampwidth,
        loop_start_sec=loop_start_frame / float(sample_rate),
        loop_start_frame=loop_start_frame,
        intro_and_body_pcm=_scale_pcm16_array(intro_and_body, gain),
        loop_body_pcm=_scale_pcm16_array(loop_body, gain),
    )


def get_chalk_audio_buffer() -> ChalkAudioBuffer | None:
    """Retorna o `ChalkAudioBuffer` em cache em memória (carregado uma única vez)."""
    global _CACHED_AUDIO_BUFFER, _AUDIO_BUFFER_LOADED
    if _AUDIO_BUFFER_LOADED:
        return _CACHED_AUDIO_BUFFER
    with _AUDIO_BUFFER_LOCK:
        if not _AUDIO_BUFFER_LOADED:
            _CACHED_AUDIO_BUFFER = load_chalk_audio_buffer()
            _AUDIO_BUFFER_LOADED = True
        return _CACHED_AUDIO_BUFFER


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


class _TapAndLoopPcmDevice(QIODevice):
    """Stream PCM em memória: toca o ataque inicial a partir de `0.0s` e faz loop a partir de `loop_start_sec`."""

    def __init__(self, audio_buffer: ChalkAudioBuffer, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._intro = audio_buffer.intro_and_body_pcm
        self._loop = audio_buffer.loop_body_pcm
        self._frame_size = max(1, audio_buffer.frame_size)
        self._in_loop = False
        self._pos = 0
        self._loop_wraps = 0

    @property
    def in_loop(self) -> bool:
        return self._in_loop

    @property
    def byte_position(self) -> int:
        return self._pos

    @property
    def loop_wraps(self) -> int:
        return self._loop_wraps

    def reset_to_start(self) -> None:
        """Reseta o cursor de leitura para `0.0s` (ataque inicial / tap no próximo traço)."""
        was_open = self.isOpen()
        if was_open:
            self.close()
        self._in_loop = False
        self._pos = 0
        if was_open:
            self.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Unbuffered)

    def isSequential(self) -> bool:
        return True

    def bytesAvailable(self) -> int:
        active_len = len(self._loop) if self._in_loop else len(self._intro)
        return max(active_len, len(self._loop)) + super().bytesAvailable()

    def readData(self, maxlen: int) -> bytes:
        if maxlen <= 0 or (not self._intro and not self._loop):
            return b""
        # Mantém leituras sempre alinhadas a `frame_size = channels * sample_width` (evita inversão L/R em estéreo)
        aligned_max = maxlen - (maxlen % self._frame_size)
        if aligned_max <= 0:
            return b""
        out = bytearray()
        remaining = aligned_max
        while remaining > 0:
            if not self._in_loop:
                chunk = self._intro[self._pos : self._pos + remaining]
                out.extend(chunk)
                self._pos += len(chunk)
                remaining -= len(chunk)
                if self._pos >= len(self._intro):
                    # Transição suave para a região de loop em `loop_start_sec` (sem repetir o tap)
                    self._in_loop = True
                    self._pos = 0
                    self._loop_wraps += 1
                    if not self._loop:
                        break
            else:
                n = len(self._loop)
                if n == 0:
                    break
                chunk = self._loop[self._pos : self._pos + remaining]
                out.extend(chunk)
                self._pos += len(chunk)
                remaining -= len(chunk)
                if self._pos >= n:
                    self._pos = 0
                    self._loop_wraps += 1
        return bytes(out)

    def writeData(self, _data) -> int:
        return -1


class ChalkSoundEngine(QObject):
    """Controlador de áudio em tempo real do giz (Tap inicial + Loop contínuo via `assets/chalk_loop.wav`)."""

    _preloadReady = Signal(object, object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        enabled: bool = DEFAULT_CHALK_SOUND_ENABLED,
        volume: int = DEFAULT_CHALK_SOUND_VOLUME,
        wav_path: Path | None = None,
        loop_start_sec: float = DEFAULT_LOOP_START_SEC,
    ) -> None:
        super().__init__(parent)
        self._enabled = bool(enabled)
        self._volume = normalize_chalk_sound_volume(volume)
        self._wav_path = wav_path
        self._loop_start_sec = max(0.0, float(loop_start_sec))
        self._audio_buffer: ChalkAudioBuffer | None = None
        self._buffer_checked: bool = False
        self._audio_sink: QAudioSink | None = None
        self._pcm_device: _TapAndLoopPcmDevice | None = None
        self._sink_playing: bool = False
        self._sink_failed: bool = False
        self._current_volume: float = 0.0
        self._target_volume: float = 0.0
        self._active: bool = False
        self._test_burst_count: int = 0
        self._preload_in_progress: bool = False
        self._preload_thread: threading.Thread | None = None
        self._closed: bool = False

        self._preloadReady.connect(
            self._on_preload_ready,
            Qt.ConnectionType.QueuedConnection,
        )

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

    @property
    def loop_start_sec(self) -> float:
        buf = self._ensure_audio_buffer()
        if buf is not None:
            return buf.loop_start_sec
        return self._loop_start_sec

    @property
    def has_audio_sample(self) -> bool:
        return self._ensure_audio_buffer() is not None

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

    def _load_buffer_sync(self) -> ChalkAudioBuffer | None:
        if self._wav_path is None and self._loop_start_sec == DEFAULT_LOOP_START_SEC:
            return get_chalk_audio_buffer()
        return load_chalk_audio_buffer(
            self._wav_path,
            loop_start_sec=self._loop_start_sec,
        )

    def _ensure_audio_buffer(self) -> ChalkAudioBuffer | None:
        if self._buffer_checked:
            return self._audio_buffer
        self._audio_buffer = self._load_buffer_sync()
        self._buffer_checked = True
        return self._audio_buffer

    def preload(self) -> None:
        """Pré-carrega `assets/chalk_loop.wav` e sonda o dispositivo de áudio em background sem travar a UI."""
        if self._closed or self._preload_in_progress:
            return
        headless = self._is_headless_platform()
        if self._buffer_checked and (headless or self._audio_sink is not None or self._sink_failed):
            return
        self._preload_in_progress = True

        def _worker() -> None:
            buf = self._audio_buffer if self._buffer_checked else self._load_buffer_sync()
            device = None
            if buf is not None and not headless and not self._closed:
                device = self._default_audio_device()
            if self._closed:
                self._preload_in_progress = False
                return
            try:
                self._preloadReady.emit(buf, device)
            except RuntimeError:
                self._preload_in_progress = False

        t = threading.Thread(target=_worker, name="chalk-audio-preload", daemon=True)
        self._preload_thread = t
        t.start()

    def _on_preload_ready(self, buf: object, device: object) -> None:
        self._preload_in_progress = False
        if self._closed:
            return
        if not self._buffer_checked:
            self._audio_buffer = buf if isinstance(buf, ChalkAudioBuffer) else None
            self._buffer_checked = True
        if (
            self._audio_buffer is not None
            and not self._is_headless_platform()
            and self._audio_sink is None
            and not self._sink_failed
        ):
            self._init_sink_with_device(self._audio_buffer, device)
            if self._active and self._current_volume > _STOP_THRESHOLD:
                self._apply_backend_volume(self._current_volume, start_if_needed=True)

    def cleanup(self) -> None:
        """Encerra timers, sink e thread de preload com segurança (sem travar no shutdown)."""
        self._closed = True
        self.mute_immediately()
        t = self._preload_thread
        self._preload_thread = None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.05)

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

    def _init_sink_with_device(self, buf: ChalkAudioBuffer, device) -> QAudioSink | None:
        if QAudioSink is None or QAudioFormat is None:
            return None
        if device is None:
            _LOG.warning("Chalk audio: no audio output device available.")
            self._sink_failed = True
            return None
        try:
            fmt = QAudioFormat()
            fmt.setSampleRate(buf.sample_rate)
            fmt.setChannelCount(buf.channels)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(fmt):
                _LOG.warning(
                    "Chalk audio: output device does not support %d Hz %d-ch Int16.",
                    buf.sample_rate,
                    buf.channels,
                )
                self._sink_failed = True
                return None
            sink = QAudioSink(device, fmt, self)
            sink.setVolume(0.0)
            pcm_dev = _TapAndLoopPcmDevice(buf, self)
            pcm_dev.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Unbuffered)
            self._audio_sink = sink
            self._pcm_device = pcm_dev
            return sink
        except Exception as exc:
            _LOG.warning("Chalk audio: QAudioSink initialization failed: %s", exc)
            self._sink_failed = True
            return None

    def _ensure_audio_sink(self) -> QAudioSink | None:
        if self._sink_failed or self._closed:
            return None
        if self._audio_sink is not None:
            return self._audio_sink
        if QAudioSink is None or QAudioFormat is None or self._is_headless_platform():
            return None
        # Evita bloquear a thread principal caso a sondagem em background ainda esteja em andamento
        if self._preload_in_progress:
            return None
        buf = self._ensure_audio_buffer()
        if buf is None:
            return None
        device = self._default_audio_device()
        return self._init_sink_with_device(buf, device)

    def compute_target_volume(self, speed_px_s: float, pressure: float) -> float:
        """Calcula o ganho alvo em [0.0, 1.0] a partir da velocidade (px/s) e pressão [0, 1]."""
        if not self._enabled or self._volume <= 0 or not self.has_audio_sample:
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

    def start_stroke(self, pressure: float = 0.7) -> bool:
        """Inicia um novo traço a partir de `0.0s` para tocar o ataque inicial (tap) do giz."""
        self._test_burst_timer.stop()
        if not self._enabled or self._volume <= 0 or not self.has_audio_sample:
            return False
        self._reset_stream_to_start()
        p = max(0.0, min(1.0, float(pressure)))
        tap_gain = max(0.0, min(1.0, self.master_gain * (0.45 + 0.55 * p)))
        self._active = True
        self._target_volume = tap_gain
        self._current_volume = tap_gain
        played = self._apply_backend_volume(self._current_volume, start_if_needed=True)
        # Se a caneta apenas encostar e não mover, faz fade-out suave após o ataque inicial
        self._stillness_timer.start(_TAP_HOLD_TIMEOUT_MS)
        if not self._envelope_timer.isActive():
            self._envelope_timer.start()
        return played

    def update_motion(self, speed_px_s: float, pressure: float) -> float:
        """Atualiza o som em tempo real durante o movimento da caneta/mouse."""
        self._test_burst_timer.stop()
        target = self.compute_target_volume(speed_px_s, pressure)
        self._target_volume = target
        if target > _STOP_THRESHOLD:
            self._active = True
            if self._current_volume < target:
                self._current_volume = 0.62 * target + 0.38 * self._current_volume
            self._apply_backend_volume(self._current_volume, start_if_needed=True)
            self._stillness_timer.start(_STILLNESS_TIMEOUT_MS)
            if not self._envelope_timer.isActive():
                self._envelope_timer.start()
        else:
            self._stillness_timer.stop()
            if self._active and not self._envelope_timer.isActive():
                self._envelope_timer.start()
        return self._target_volume

    def play_test_burst(self, *, duration_ms: int = _TEST_BURST_DURATION_MS) -> bool:
        """Toca um breve trecho do sample real a partir de `0.0s` (tap + risco) no volume atual."""
        self._test_burst_count += 1
        if not self.has_audio_sample:
            return False
        self._reset_stream_to_start()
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
        """Silencia instantaneamente, para o `QAudioSink` e reseta o cursor para `0.0s`."""
        self._stillness_timer.stop()
        self._envelope_timer.stop()
        self._test_burst_timer.stop()
        self._target_volume = 0.0
        self._current_volume = 0.0
        self._active = False
        self._stop_sink_and_reset()

    def _stop_sink_and_reset(self) -> None:
        sink = self._audio_sink
        if sink is not None and self._sink_playing:
            try:
                sink.setVolume(0.0)
                sink.stop()
            except Exception:
                pass
            self._sink_playing = False
        if self._pcm_device is not None:
            self._pcm_device.reset_to_start()

    def _reset_stream_to_start(self) -> None:
        self._stop_sink_and_reset()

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
