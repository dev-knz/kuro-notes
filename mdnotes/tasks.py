"""Armazenamento compartilhado de tarefas (com data opcional) e utilitários de data em pt-BR."""

from __future__ import annotations

import json
import uuid
import weakref
from collections.abc import Callable

from PySide6.QtCore import QDate, QSettings, Qt

from . import i18n

MONTH_NAMES_PT: tuple[str, ...] = (
    "Janeiro",
    "Fevereiro",
    "Março",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
)

MONTH_NAMES_EN: tuple[str, ...] = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

MONTH_SHORT_PT: tuple[str, ...] = (
    "jan",
    "fev",
    "mar",
    "abr",
    "mai",
    "jun",
    "jul",
    "ago",
    "set",
    "out",
    "nov",
    "dez",
)

MONTH_SHORT_EN: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

# Domingo = 0 .. Sábado = 6
WEEKDAY_SHORT_PT: tuple[str, ...] = ("Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb")
WEEKDAY_SHORT_EN: tuple[str, ...] = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
WEEKDAY_FULL_PT: tuple[str, ...] = (
    "Domingo",
    "Segunda",
    "Terça",
    "Quarta",
    "Quinta",
    "Sexta",
    "Sábado",
)
WEEKDAY_FULL_EN: tuple[str, ...] = (
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
)


def qdate_weekday_sunday_zero(qdate: QDate) -> int:
    """Converte QDate.dayOfWeek() (1=Seg..7=Dom) para índice 0=Dom..6=Sáb."""
    return qdate.dayOfWeek() % 7


def qdate_weekday_monday_zero(qdate: QDate) -> int:
    """Converte QDate.dayOfWeek() (1=Seg..7=Dom) para índice 0=Seg..6=Dom."""
    return qdate.dayOfWeek() - 1


def normalize_iso_date(value: str | QDate | None) -> str | None:
    """Normaliza uma data para string ISO 'YYYY-MM-DD' ou retorna None se inválida/vazia."""
    if value is None:
        return None
    if isinstance(value, QDate):
        return value.toString("yyyy-MM-dd") if value.isValid() else None
    raw = str(value).strip()
    if not raw:
        return None
    parsed = QDate.fromString(raw, Qt.DateFormat.ISODate)
    if not parsed.isValid():
        return None
    return parsed.toString("yyyy-MM-dd")


def parse_iso_date(value: str | None) -> QDate | None:
    """Converte 'YYYY-MM-DD' para QDate válido ou None."""
    norm = normalize_iso_date(value)
    if not norm:
        return None
    parsed = QDate.fromString(norm, Qt.DateFormat.ISODate)
    return parsed if parsed.isValid() else None


def format_month_year(year: int, month: int, language: str | None = None) -> str:
    """Ex.: 'December 2026' (en) ou 'Dezembro 2026' (pt_BR)."""
    lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
    names = MONTH_NAMES_PT if lang == i18n.LANG_PT_BR else MONTH_NAMES_EN
    name = names[max(1, min(12, month)) - 1]
    return f"{name} {year}"


def format_month_short(month: int, language: str | None = None) -> str:
    """Ex.: 'Nov' (en) ou 'nov' (pt_BR)."""
    lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
    shorts = MONTH_SHORT_PT if lang == i18n.LANG_PT_BR else MONTH_SHORT_EN
    return shorts[max(1, min(12, month)) - 1]


def format_day_heading(qdate: QDate, language: str | None = None) -> str:
    """Ex.: 'Wednesday, December 16' (en) ou 'Quarta, 16 de dezembro' (pt_BR)."""
    lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
    idx = qdate_weekday_sunday_zero(qdate)
    if lang == i18n.LANG_PT_BR:
        weekday = WEEKDAY_FULL_PT[idx]
        month = MONTH_NAMES_PT[qdate.month() - 1].lower()
        return f"{weekday}, {qdate.day()} de {month}"
    weekday = WEEKDAY_FULL_EN[idx]
    month = MONTH_NAMES_EN[qdate.month() - 1]
    return f"{weekday}, {month} {qdate.day()}"


def format_day_heading_short(qdate: QDate, language: str | None = None) -> str:
    """Ex.: 'Wednesday, Dec 30' (en) ou 'Quarta, 30 dez' (pt_BR)."""
    lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
    idx = qdate_weekday_sunday_zero(qdate)
    if lang == i18n.LANG_PT_BR:
        weekday = WEEKDAY_FULL_PT[idx]
        month = MONTH_SHORT_PT[qdate.month() - 1]
        return f"{weekday}, {qdate.day()} {month}"
    weekday = WEEKDAY_FULL_EN[idx]
    month = MONTH_SHORT_EN[qdate.month() - 1]
    return f"{weekday}, {month} {qdate.day()}"


def format_short_date_badge(
    iso_date: str, today: QDate | None = None, language: str | None = None
) -> str:
    """Formata uma data ISO para etiqueta compacta ('Today'/'Hoje', 'Tomorrow'/'Amanhã', etc.)."""
    qdate = parse_iso_date(iso_date)
    if qdate is None:
        return ""
    lang = i18n.normalize_language(language) if language is not None else i18n.get_language()
    ref = today if (today is not None and today.isValid()) else QDate.currentDate()
    delta = ref.daysTo(qdate)
    if delta == 0:
        return i18n.tr("calendar.today", language=lang)
    if delta == 1:
        return i18n.tr("calendar.tomorrow", language=lang)
    if delta == -1:
        return i18n.tr("calendar.yesterday", language=lang)
    shorts = MONTH_SHORT_PT if lang == i18n.LANG_PT_BR else MONTH_SHORT_EN
    month_short = shorts[qdate.month() - 1]
    if qdate.year() != ref.year():
        return f"{qdate.day():02d} {month_short} {qdate.year()}"
    return f"{qdate.day():02d} {month_short}"


class TaskStore:
    """Repositório persistente de tarefas compartilhado entre Barra Lateral Direita e Calendário."""

    def __init__(self, settings: QSettings | None = None) -> None:
        self._settings = settings if settings is not None else QSettings()
        self._listeners: list[weakref.ref[Callable[[], None]] | Callable[[], None]] = []
        self._tasks: list[dict] = self._load()

    def subscribe(self, callback: Callable[[], None]) -> None:
        """Inscreve um listener sem criar ciclo forte com métodos ligados a widgets Qt."""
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

    def _load(self) -> list[dict]:
        raw = self._settings.value("tasksList", "", str)
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                return []
            valid: list[dict] = []
            for item in parsed:
                if isinstance(item, dict) and str(item.get("text", "")).strip():
                    valid.append(
                        {
                            "id": str(item.get("id") or uuid.uuid4().hex[:10]),
                            "text": str(item["text"]).strip(),
                            "done": bool(item.get("done", False)),
                            "date": normalize_iso_date(item.get("date")),
                        }
                    )
            return valid
        except (ValueError, TypeError):
            return []

    def _save(self) -> None:
        self._settings.setValue("tasksList", json.dumps(self._tasks, ensure_ascii=False))
        self._settings.sync()
        self._notify()

    def reload(self) -> None:
        self._tasks = self._load()
        self._notify()

    def tasks(self) -> list[dict]:
        return [dict(t) for t in self._tasks]

    def task_by_id(self, task_id: str) -> dict | None:
        for task in self._tasks:
            if task["id"] == task_id:
                return dict(task)
        return None

    def tasks_for_date(self, date: str | QDate) -> list[dict]:
        iso = normalize_iso_date(date)
        if not iso:
            return []
        return [dict(t) for t in self._tasks if t.get("date") == iso]

    def undated_tasks(self) -> list[dict]:
        return [dict(t) for t in self._tasks if not t.get("date")]

    def tasks_by_date(self) -> dict[str, list[dict]]:
        grouped: dict[str, list[dict]] = {}
        for task in self._tasks:
            iso = task.get("date")
            if iso:
                grouped.setdefault(iso, []).append(dict(task))
        return grouped

    def add_task(
        self,
        text: str,
        done: bool = False,
        date: str | QDate | None = None,
    ) -> dict | None:
        clean = text.strip()
        if not clean:
            return None
        task = {
            "id": uuid.uuid4().hex[:10],
            "text": clean,
            "done": bool(done),
            "date": normalize_iso_date(date),
        }
        self._tasks.append(task)
        self._save()
        return dict(task)

    def toggle_task(self, task_id: str) -> bool:
        for task in self._tasks:
            if task["id"] == task_id:
                task["done"] = not task["done"]
                self._save()
                return True
        return False

    def rename_task(self, task_id: str, new_text: str) -> bool:
        clean = new_text.strip()
        if not clean:
            return False
        for task in self._tasks:
            if task["id"] == task_id:
                if task["text"] == clean:
                    return False
                task["text"] = clean
                self._save()
                return True
        return False

    def set_task_date(self, task_id: str, date: str | QDate | None) -> bool:
        norm = normalize_iso_date(date)
        for task in self._tasks:
            if task["id"] == task_id:
                if task.get("date") == norm:
                    return False
                task["date"] = norm
                self._save()
                return True
        return False

    def delete_task(self, task_id: str) -> bool:
        before = len(self._tasks)
        self._tasks = [t for t in self._tasks if t["id"] != task_id]
        if len(self._tasks) != before:
            self._save()
            return True
        return False

    def move_task(self, task_id: str, delta: int) -> bool:
        idx = next((i for i, t in enumerate(self._tasks) if t["id"] == task_id), -1)
        if idx < 0:
            return False
        new_idx = max(0, min(len(self._tasks) - 1, idx + delta))
        if new_idx == idx:
            return False
        task = self._tasks.pop(idx)
        self._tasks.insert(new_idx, task)
        self._save()
        return True

    def clear_completed_tasks(self, date: str | QDate | None = None) -> int:
        iso = normalize_iso_date(date) if date is not None else None
        if iso is None:
            remaining = [t for t in self._tasks if not t["done"]]
        else:
            remaining = [t for t in self._tasks if not (t["done"] and t.get("date") == iso)]
        removed = len(self._tasks) - len(remaining)
        if removed > 0:
            self._tasks = remaining
            self._save()
        return removed
