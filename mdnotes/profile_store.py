"""Persistência local atômica de perfil do usuário, meta/countdown e scratchpad diário.

Armazena um JSON leve fora do vault de notas Markdown do usuário (ao lado das
configurações locais do app), com leitura resiliente a arquivos ausentes ou
corrompidos e helpers puros para saudação, contagem regressiva e tarefas em
notas diárias.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, QStandardPaths

PROFILE_FILENAME = "profile.json"
MIN_POMODORO_GOAL = 1
MAX_POMODORO_GOAL = 16
DEFAULT_POMODORO_GOAL = 4
_MAX_SCRATCHPAD_DAYS = 120

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TASK_LINE_RE = re.compile(r"^(\s*[-*+]\s+\[)([ xX])(\]\s*)(.*)$")


@dataclass(frozen=True)
class ProfileData:
    """Snapshot imutável das preferências pessoais exibidas na aba Today e Settings."""

    display_name: str = ""
    milestone_title: str = ""
    milestone_detail: str = ""
    milestone_date: str = ""
    daily_pomodoro_goal: int = DEFAULT_POMODORO_GOAL
    onboarding_completed: bool = False
    start_on_today: bool = False


@dataclass(frozen=True)
class DailyNoteTask:
    """Representa um item de checkbox (`- [ ]` / `- [x]`) lido de uma nota diária Markdown."""

    line_index: int
    text: str
    done: bool


def normalize_iso_date_str(value: Any) -> str:
    """Normaliza uma data ISO `YYYY-MM-DD` ou retorna `""` se vazia/inválida."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raw = str(value or "").strip()
    if not raw or not _ISO_DATE_RE.match(raw):
        return ""
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return ""


def clamp_pomodoro_goal(value: Any) -> int:
    """Garante que a meta diária de Pomodoros esteja no intervalo `[1, 16]`."""
    try:
        num = int(value)
    except (ValueError, TypeError):
        return DEFAULT_POMODORO_GOAL
    return max(MIN_POMODORO_GOAL, min(MAX_POMODORO_GOAL, num))


def greeting_period_for_hour(hour: int) -> str:
    """Retorna `'morning'`, `'afternoon'` ou `'evening'` para a hora local (0..23)."""
    h = int(hour) % 24
    if 5 <= h < 12:
        return "morning"
    if 12 <= h < 18:
        return "afternoon"
    return "evening"


def compute_milestone_countdown(
    milestone_date: str,
    *,
    today: date | None = None,
) -> int | None:
    """Retorna dias restantes até `milestone_date` (`>0` futuro, `0` hoje, `<0` passado, `None` sem data)."""
    iso = normalize_iso_date_str(milestone_date)
    if not iso:
        return None
    ref = today if today is not None else date.today()
    target = date.fromisoformat(iso)
    return (target - ref).days


def estimate_review_minutes(card_count: int) -> int:
    """Estimativa realista de tempo de revisão (~1,5 min por card pendente)."""
    count = max(0, int(card_count))
    if count <= 0:
        return 0
    return max(1, int(round(count * 1.5)))


def parse_daily_note_tasks(markdown: str) -> list[DailyNoteTask]:
    """Extrai checkboxes Markdown (`- [ ]` / `- [x]`) ignorando linhas vazias de template."""
    tasks: list[DailyNoteTask] = []
    for idx, line in enumerate(markdown.splitlines()):
        match = _TASK_LINE_RE.match(line)
        if not match:
            continue
        text = match.group(4).strip()
        if not text:
            continue
        done = match.group(2).lower() == "x"
        tasks.append(DailyNoteTask(line_index=idx, text=text, done=done))
    return tasks


def toggle_daily_note_task_in_markdown(markdown: str, line_index: int) -> str:
    """Alterna o checkbox na linha `line_index` preservando o restante do arquivo intacto."""
    lines = markdown.splitlines(keepends=True)
    if line_index < 0 or line_index >= len(lines):
        return markdown
    raw_line = lines[line_index]
    ending = ""
    body = raw_line
    if body.endswith("\r\n"):
        ending = "\r\n"
        body = body[:-2]
    elif body.endswith("\n"):
        ending = "\n"
        body = body[:-1]
    match = _TASK_LINE_RE.match(body)
    if not match:
        return markdown
    new_mark = " " if match.group(2).lower() == "x" else "x"
    lines[line_index] = f"{match.group(1)}{new_mark}{match.group(3)}{match.group(4)}{ending}"
    return "".join(lines)


def default_profile_path(settings: QSettings | None = None) -> Path:
    """Resolve o caminho padrão do `profile.json` ao lado do config local do app."""
    if settings is not None:
        raw_name = str(settings.fileName() or "").strip()
        if raw_name and not raw_name.startswith("\\") and not raw_name.upper().startswith("HKEY_"):
            candidate = Path(raw_name).expanduser()
            if candidate.parent != Path("."):
                return candidate.with_name(PROFILE_FILENAME)
    loc = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
    if loc:
        return Path(loc) / PROFILE_FILENAME
    return Path.home() / ".config" / "TaeNotes" / PROFILE_FILENAME


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 8) -> None:
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt >= attempts - 1:
                raise
            time.sleep(0.01 * (attempt + 1))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class ProfileStore:
    """Repositório local atômico de perfil, meta/countdown e scratchpad diário."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        settings: QSettings | None = None,
    ) -> None:
        self._path: Path = (
            Path(path).expanduser() if path is not None else default_profile_path(settings)
        )
        self._listeners: list[weakref.ref[Callable[[], None]] | Callable[[], None]] = []
        self._profile: ProfileData = ProfileData()
        self._scratchpad_by_date: dict[str, str] = {}
        self.reload(notify=False)

    @property
    def path(self) -> Path:
        return self._path

    @property
    def profile(self) -> ProfileData:
        return self._profile

    def subscribe(self, callback: Callable[[], None]) -> None:
        ref: weakref.ref[Callable[[], None]] | Callable[[], None]
        if getattr(callback, "__self__", None) is not None:
            ref = weakref.WeakMethod(callback)
        else:
            ref = callback
        if ref not in self._listeners:
            self._listeners.append(ref)

    def unsubscribe(self, callback: Callable[[], None]) -> None:
        remaining = []
        for entry in self._listeners:
            fn = entry() if isinstance(entry, weakref.ref) else entry
            if fn is not None and fn != callback:
                remaining.append(entry)
        self._listeners = remaining

    def _notify(self) -> None:
        alive = []
        callbacks: list[Callable[[], None]] = []
        for entry in self._listeners:
            fn = entry() if isinstance(entry, weakref.ref) else entry
            if fn is not None:
                alive.append(entry)
                callbacks.append(fn)
        self._listeners = alive
        for fn in callbacks:
            fn()

    def reload(self, *, notify: bool = True) -> None:
        profile = ProfileData()
        scratchpads: dict[str, str] = {}
        if self._path.is_file():
            try:
                raw = self._path.read_text(encoding="utf-8")
                parsed = json.loads(raw)
            except (OSError, ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict):
                profile = ProfileData(
                    display_name=str(parsed.get("display_name") or "").strip()[:80],
                    milestone_title=str(parsed.get("milestone_title") or "").strip()[:120],
                    milestone_detail=str(parsed.get("milestone_detail") or "").strip()[:160],
                    milestone_date=normalize_iso_date_str(parsed.get("milestone_date")),
                    daily_pomodoro_goal=clamp_pomodoro_goal(
                        parsed.get("daily_pomodoro_goal", DEFAULT_POMODORO_GOAL)
                    ),
                    onboarding_completed=bool(parsed.get("onboarding_completed", False)),
                    start_on_today=bool(parsed.get("start_on_today", False)),
                )
                raw_pads = parsed.get("scratchpad_by_date")
                if isinstance(raw_pads, dict):
                    for key, val in raw_pads.items():
                        iso = normalize_iso_date_str(key)
                        if iso and isinstance(val, str):
                            scratchpads[iso] = val
        self._profile = profile
        self._scratchpad_by_date = scratchpads
        if notify:
            self._notify()

    def _persist(self) -> None:
        # Limita crescimento histórico do scratchpad diário mantendo os dias mais recentes
        if len(self._scratchpad_by_date) > _MAX_SCRATCHPAD_DAYS:
            sorted_keys = sorted(self._scratchpad_by_date.keys())
            for old_key in sorted_keys[: len(sorted_keys) - _MAX_SCRATCHPAD_DAYS]:
                self._scratchpad_by_date.pop(old_key, None)

        payload: dict[str, Any] = {
            "version": 1,
            "display_name": self._profile.display_name,
            "milestone_title": self._profile.milestone_title,
            "milestone_detail": self._profile.milestone_detail,
            "milestone_date": self._profile.milestone_date,
            "daily_pomodoro_goal": self._profile.daily_pomodoro_goal,
            "onboarding_completed": self._profile.onboarding_completed,
            "start_on_today": self._profile.start_on_today,
            "scratchpad_by_date": dict(self._scratchpad_by_date),
        }
        _atomic_write_json(self._path, payload)

    def update_profile(
        self,
        *,
        display_name: str | None = None,
        milestone_title: str | None = None,
        milestone_detail: str | None = None,
        milestone_date: str | None = None,
        daily_pomodoro_goal: int | None = None,
        onboarding_completed: bool | None = None,
        start_on_today: bool | None = None,
    ) -> ProfileData:
        cur = self._profile
        updated = ProfileData(
            display_name=(
                cur.display_name if display_name is None else str(display_name).strip()[:80]
            ),
            milestone_title=(
                cur.milestone_title
                if milestone_title is None
                else str(milestone_title).strip()[:120]
            ),
            milestone_detail=(
                cur.milestone_detail
                if milestone_detail is None
                else str(milestone_detail).strip()[:160]
            ),
            milestone_date=(
                cur.milestone_date
                if milestone_date is None
                else normalize_iso_date_str(milestone_date)
            ),
            daily_pomodoro_goal=(
                cur.daily_pomodoro_goal
                if daily_pomodoro_goal is None
                else clamp_pomodoro_goal(daily_pomodoro_goal)
            ),
            onboarding_completed=(
                cur.onboarding_completed
                if onboarding_completed is None
                else bool(onboarding_completed)
            ),
            start_on_today=(
                cur.start_on_today if start_on_today is None else bool(start_on_today)
            ),
        )
        if updated != cur or not self._path.is_file():
            self._profile = updated
            self._persist()
            self._notify()
        return self._profile

    def get_scratchpad(self, target_date: date | datetime | str | None = None) -> str:
        iso = normalize_iso_date_str(target_date if target_date is not None else date.today())
        if not iso:
            return ""
        return self._scratchpad_by_date.get(iso, "")

    def set_scratchpad(
        self,
        text: str,
        target_date: date | datetime | str | None = None,
        *,
        notify: bool = False,
    ) -> bool:
        iso = normalize_iso_date_str(target_date if target_date is not None else date.today())
        if not iso:
            return False
        clean = str(text)
        prev = self._scratchpad_by_date.get(iso, "")
        if clean == prev:
            return False
        if clean:
            self._scratchpad_by_date[iso] = clean
        else:
            self._scratchpad_by_date.pop(iso, None)
        self._persist()
        if notify:
            self._notify()
        return True
