"""Rastreador automático de tempo ativo de estudo (idle-aware) em Python puro.

Contabiliza tempo real de foco ativo sem depender do Pomodoro, ignorando pausas
acima de `idle_timeout_s` (padrão: 300s / 5 min), cortando segmentos na virada
da meia-noite local e persistindo de forma leve em `<workspace>/.tae-notes/study_activity.jsonl`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path

from .pomodoro_log import DEFAULT_TARGET, METADATA_DIR_NAME, extract_subject

ACTIVITY_FILENAME = "study_activity.jsonl"
DEFAULT_IDLE_TIMEOUT_S = 300.0
DEFAULT_FLUSH_INTERVAL_S = 60.0


@dataclass(frozen=True)
class ActivitySegment:
    """Segmento contínuo de atividade de estudo em um único dia local."""

    start_ts: str
    end_ts: str
    date: str
    duration_seconds: int
    subject: str


def _default_clock() -> datetime:
    return datetime.now().astimezone()


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        local_tz = datetime.now().astimezone().tzinfo
        return dt.replace(tzinfo=local_tz)
    return dt


def split_segment_by_local_day(
    start: datetime,
    end: datetime,
    subject: str,
) -> list[ActivitySegment]:
    """Divide um intervalo `[start, end]` na virada da meia-noite local."""
    s = _ensure_aware(start)
    e = _ensure_aware(end)
    if e <= s:
        return []

    clean_subject = extract_subject(subject)
    segments: list[ActivitySegment] = []
    cursor = s
    while cursor.date() < e.date():
        next_day = cursor.date() + timedelta(days=1)
        midnight = datetime.combine(next_day, time.min, tzinfo=cursor.tzinfo)
        secs = int(round((midnight - cursor).total_seconds()))
        if secs > 0:
            segments.append(
                ActivitySegment(
                    start_ts=cursor.isoformat(timespec="seconds"),
                    end_ts=midnight.isoformat(timespec="seconds"),
                    date=cursor.date().isoformat(),
                    duration_seconds=secs,
                    subject=clean_subject,
                )
            )
        cursor = midnight

    secs = int(round((e - cursor).total_seconds()))
    if secs > 0:
        segments.append(
            ActivitySegment(
                start_ts=cursor.isoformat(timespec="seconds"),
                end_ts=e.isoformat(timespec="seconds"),
                date=cursor.date().isoformat(),
                duration_seconds=secs,
                subject=clean_subject,
            )
        )
    return segments


class ActiveStudyTracker:
    """Rastreia tempo ativo de estudo com detecção de ociosidade e flush periódico."""

    def __init__(
        self,
        workspace: Path | None = None,
        *,
        idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
        flush_interval_s: float = DEFAULT_FLUSH_INTERVAL_S,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._workspace: Path | None = (
            Path(workspace).expanduser().resolve() if workspace is not None else None
        )
        self._idle_timeout_s: float = max(1.0, float(idle_timeout_s))
        self._flush_interval_s: float = max(1.0, float(flush_interval_s))
        self._clock: Callable[[], datetime] = clock or _default_clock

        self._window_active: bool = True
        self._seg_start: datetime | None = None
        self._last_ping: datetime | None = None
        self._current_subject: str = DEFAULT_TARGET
        self._pending: list[ActivitySegment] = []
        self._last_flush_dt: datetime | None = None

    @property
    def workspace(self) -> Path | None:
        return self._workspace

    @property
    def idle_timeout_s(self) -> float:
        return self._idle_timeout_s

    @property
    def log_path(self) -> Path | None:
        if self._workspace is None:
            return None
        return self._workspace / METADATA_DIR_NAME / ACTIVITY_FILENAME

    def set_workspace(self, workspace: Path | None) -> None:
        self.flush()
        self._workspace = (
            Path(workspace).expanduser().resolve() if workspace is not None else None
        )
        self._seg_start = None
        self._last_ping = None
        self._pending.clear()
        self._last_flush_dt = None

    def set_window_active(self, active: bool, *, ts: datetime | None = None) -> None:
        flag = bool(active)
        if flag == self._window_active:
            return
        self._window_active = flag
        if not flag:
            # Ao perder foco da janela, fecha o segmento no último ping sem somar tempo ocioso
            self._close_open_segment()
            self.flush(ts=ts)

    def _close_open_segment(self) -> None:
        if self._seg_start is not None and self._last_ping is not None:
            if self._last_ping > self._seg_start:
                self._pending.extend(
                    split_segment_by_local_day(
                        self._seg_start, self._last_ping, self._current_subject
                    )
                )
        self._seg_start = None
        self._last_ping = None

    def record_activity(self, subject: str | None, *, ts: datetime | None = None) -> int:
        """Registra um ping de atividade; retorna segundos acumulados neste ping."""
        if not self._window_active:
            return 0

        now = _ensure_aware(ts if ts is not None else self._clock())
        clean_subject = extract_subject(subject or "")

        if self._seg_start is None or self._last_ping is None:
            self._seg_start = now
            self._last_ping = now
            self._current_subject = clean_subject
            if self._last_flush_dt is None:
                self._last_flush_dt = now
            return 0

        delta = (now - self._last_ping).total_seconds()
        if delta <= 0.0:
            if clean_subject != self._current_subject:
                self._close_open_segment()
                self._seg_start = now
                self._last_ping = now
                self._current_subject = clean_subject
            return 0

        if delta > self._idle_timeout_s:
            # Pausa maior que o limiar: fecha o segmento anterior sem somar tempo ocioso
            self._close_open_segment()
            self._seg_start = now
            self._last_ping = now
            self._current_subject = clean_subject
            self._maybe_throttled_flush(now)
            return 0

        accumulated = int(round(delta))
        if clean_subject != self._current_subject:
            # Troca de matéria durante sessão contínua: fecha até `now` na matéria anterior
            self._pending.extend(
                split_segment_by_local_day(self._seg_start, now, self._current_subject)
            )
            self._seg_start = now
            self._last_ping = now
            self._current_subject = clean_subject
        else:
            self._last_ping = now

        self._maybe_throttled_flush(now)
        return accumulated

    def _maybe_throttled_flush(self, now: datetime) -> None:
        if self._last_flush_dt is None:
            self._last_flush_dt = now
            return
        if (now - self._last_flush_dt).total_seconds() >= self._flush_interval_s:
            # Rotaciona o segmento aberto para disco preservando continuidade
            if self._seg_start is not None and self._last_ping is not None and self._last_ping > self._seg_start:
                self._pending.extend(
                    split_segment_by_local_day(
                        self._seg_start, self._last_ping, self._current_subject
                    )
                )
                self._seg_start = self._last_ping
            self.flush(ts=now, close_open=False)

    def flush(self, *, ts: datetime | None = None, close_open: bool = True) -> int:
        """Persiste segmentos pendentes em disco (append JSONL UTF-8)."""
        if close_open:
            self._close_open_segment()

        now = _ensure_aware(ts if ts is not None else self._clock())
        self._last_flush_dt = now

        path = self.log_path
        if path is None or not self._pending:
            return 0

        to_write = list(self._pending)
        self._pending.clear()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as fh:
                for seg in to_write:
                    payload = {
                        "start_ts": seg.start_ts,
                        "end_ts": seg.end_ts,
                        "date": seg.date,
                        "duration_seconds": seg.duration_seconds,
                        "subject": seg.subject,
                    }
                    fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            return 0
        return len(to_write)

    def list_segments(self, *, include_in_memory: bool = True) -> list[ActivitySegment]:
        """Lê segmentos persistidos em disco e opcionalmente inclui os pendentes em memória."""
        segments: list[ActivitySegment] = []
        path = self.log_path
        if path is not None and path.is_file():
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            for line in lines:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                start_ts = str(data.get("start_ts") or "").strip()
                end_ts = str(data.get("end_ts") or "").strip()
                iso_date = str(data.get("date") or "").strip()
                try:
                    dur = int(data.get("duration_seconds", 0))
                except (TypeError, ValueError):
                    continue
                if dur <= 0 or not iso_date:
                    continue
                subj = extract_subject(str(data.get("subject") or ""))
                segments.append(
                    ActivitySegment(
                        start_ts=start_ts or f"{iso_date}T00:00:00",
                        end_ts=end_ts or f"{iso_date}T00:00:00",
                        date=iso_date,
                        duration_seconds=dur,
                        subject=subj,
                    )
                )

        if include_in_memory:
            segments.extend(self._pending)
            if self._seg_start is not None and self._last_ping is not None and self._last_ping > self._seg_start:
                segments.extend(
                    split_segment_by_local_day(
                        self._seg_start, self._last_ping, self._current_subject
                    )
                )
        return segments
