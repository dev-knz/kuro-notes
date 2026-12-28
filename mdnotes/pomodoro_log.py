"""Persistência local e agregação leve das sessões de foco concluídas no Pomodoro."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

METADATA_DIR_NAME = ".tae-notes"
LOG_FILENAME = "pomodoro_sessions.jsonl"
DEFAULT_TARGET = "Geral"


@dataclass(frozen=True)
class PomodoroSession:
    """Registro de um ciclo de foco concluído no Pomodoro."""

    timestamp: str
    date: str
    duration_minutes: int
    target: str
    subject: str = ""


def extract_subject(target: str, subject: str = "") -> str:
    """Extrai a pasta/matéria de topo a partir de `subject` explícito ou `target`."""
    explicit = (subject or "").strip()
    if explicit:
        return explicit
    raw = (target or "").strip().replace("\\", "/")
    if not raw:
        return DEFAULT_TARGET
    parts = [part.strip() for part in raw.split("/") if part.strip()]
    if len(parts) >= 2:
        return parts[0]
    return parts[0] if parts else DEFAULT_TARGET


@dataclass(frozen=True)
class FocusSummary:
    """Resumo agregado de tempo focado hoje e nos últimos N dias."""

    today_minutes: int = 0
    today_cycles: int = 0
    week_minutes: int = 0
    week_cycles: int = 0
    top_targets: tuple[tuple[str, int], ...] = ()


def format_focus_duration(minutes: int) -> str:
    """Formata uma duração em minutos de forma compacta (ex.: '0m', '25m', '1h', '1h 15m')."""
    total = max(0, int(minutes))
    if total < 60:
        return f"{total}m"
    hours, rem = divmod(total, 60)
    if rem == 0:
        return f"{hours}h"
    return f"{hours}h {rem}m"


class PomodoroLogStore:
    """Armazena sessões de foco em `<workspace>/.tae-notes/pomodoro_sessions.jsonl`."""

    def __init__(self, workspace: Path | None = None) -> None:
        self._workspace: Path | None = (
            Path(workspace).expanduser().resolve() if workspace is not None else None
        )

    @property
    def workspace(self) -> Path | None:
        return self._workspace

    @property
    def log_path(self) -> Path | None:
        if self._workspace is None:
            return None
        return self._workspace / METADATA_DIR_NAME / LOG_FILENAME

    def set_workspace(self, workspace: Path | None) -> None:
        self._workspace = (
            Path(workspace).expanduser().resolve() if workspace is not None else None
        )

    def record_focus_session(
        self,
        *,
        duration_minutes: int,
        target: str | None = None,
        subject: str | None = None,
        now: datetime | None = None,
    ) -> PomodoroSession | None:
        """Registra um ciclo de foco concluído no arquivo JSONL do workspace."""
        path = self.log_path
        if path is None or int(duration_minutes) <= 0:
            return None

        dt = now if now is not None else datetime.now().astimezone()
        clean_target = (target or "").strip() or DEFAULT_TARGET
        clean_subject = (subject or "").strip()
        if not clean_subject:
            clean_subject = extract_subject(clean_target)
        session = PomodoroSession(
            timestamp=dt.isoformat(timespec="seconds"),
            date=dt.date().isoformat(),
            duration_minutes=int(duration_minutes),
            target=clean_target,
            subject=clean_subject,
        )

        path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, object] = {
            "timestamp": session.timestamp,
            "date": session.date,
            "duration_minutes": session.duration_minutes,
            "target": session.target,
        }
        if clean_subject:
            payload["subject"] = clean_subject
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return session

    def list_sessions(self) -> list[PomodoroSession]:
        """Lê todas as sessões válidas registradas no arquivo JSONL."""
        path = self.log_path
        if path is None or not path.is_file():
            return []

        sessions: list[PomodoroSession] = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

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
            ts = str(data.get("timestamp") or "").strip()
            iso_date = str(data.get("date") or "").strip()
            if not iso_date and ts:
                try:
                    iso_date = datetime.fromisoformat(ts).date().isoformat()
                except ValueError:
                    continue
            try:
                date.fromisoformat(iso_date)
                duration = int(data.get("duration_minutes", 0))
            except (ValueError, TypeError):
                continue
            if duration <= 0:
                continue
            target = str(data.get("target") or "").strip() or DEFAULT_TARGET
            subject = str(data.get("subject") or "").strip()
            sessions.append(
                PomodoroSession(
                    timestamp=ts or f"{iso_date}T00:00:00",
                    date=iso_date,
                    duration_minutes=duration,
                    target=target,
                    subject=subject,
                )
            )
        return sessions

    def minutes_by_date(self) -> dict[str, int]:
        """Retorna o total de minutos focados agrupado por data ISO ('YYYY-MM-DD')."""
        totals: dict[str, int] = {}
        for session in self.list_sessions():
            totals[session.date] = totals.get(session.date, 0) + session.duration_minutes
        return totals

    def summarize(
        self,
        *,
        days: int = 7,
        top_n: int = 3,
        today: date | None = None,
    ) -> FocusSummary:
        """Agrega foco de hoje e dos últimos `days` dias (incluindo hoje) com principais alvos."""
        today_date = today if today is not None else date.today()
        start_date = today_date - timedelta(days=max(days, 1) - 1)
        today_iso = today_date.isoformat()

        today_minutes = 0
        today_cycles = 0
        week_minutes = 0
        week_cycles = 0
        by_target: dict[str, int] = {}

        for session in self.list_sessions():
            try:
                sess_date = date.fromisoformat(session.date)
            except ValueError:
                continue
            if start_date <= sess_date <= today_date:
                week_minutes += session.duration_minutes
                week_cycles += 1
                by_target[session.target] = (
                    by_target.get(session.target, 0) + session.duration_minutes
                )
            if session.date == today_iso:
                today_minutes += session.duration_minutes
                today_cycles += 1

        ranked = sorted(by_target.items(), key=lambda item: (-item[1], item[0].casefold()))
        return FocusSummary(
            today_minutes=today_minutes,
            today_cycles=today_cycles,
            week_minutes=week_minutes,
            week_cycles=week_cycles,
            top_targets=tuple(ranked[: max(0, top_n)]),
        )
