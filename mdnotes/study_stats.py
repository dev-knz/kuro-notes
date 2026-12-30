"""Motor de agregação de estatísticas de estudo em Python puro (sem dependências Qt).

Agrega dados locais de `PomodoroLogStore` (sessões de foco) e `FlashcardStore`
(baralhos, cards e `review_logs`) usando sempre datas no fuso horário local.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any

from .flashcards.scheduler import (
    STATE_LEARNING,
    STATE_NEW,
    STATE_RELEARNING,
    STATE_REVIEW,
)
from .flashcards.store import CONSOLIDATED_INTERVAL_DAYS
from .pomodoro_log import DEFAULT_TARGET, extract_subject

_GENERAL_ALIASES: frozenset[str] = frozenset({"", "geral", "general", "sem categoria"})
_POSITIVE_RATINGS: frozenset[str] = frozenset({"good", "easy", "3", "4"})


@dataclass(frozen=True)
class HeatmapDay:
    """Atividade agregada de um único dia local para o heatmap."""

    day: date
    focus_minutes: int = 0
    review_count: int = 0
    level_combined: int = 0
    level_focus: int = 0
    level_reviews: int = 0


@dataclass(frozen=True)
class HeatmapSeries:
    """Série temporal do heatmap diário com métricas de consistência."""

    days: tuple[HeatmapDay, ...]
    current_streak: int = 0
    longest_streak: int = 0
    active_days: int = 0
    total_focus_minutes: int = 0
    total_reviews: int = 0


@dataclass(frozen=True)
class SubjectStat:
    """Tempo de foco agregado por pasta/matéria."""

    subject: str
    is_general: bool
    focus_seconds: int
    focus_minutes: int
    session_count: int
    percent: float


@dataclass(frozen=True)
class DeckMasteryStat:
    """Taxa de acerto, distribuição de domínio e pendências por baralho."""

    deck_id: int
    deck_name: str
    total_cards: int
    new_count: int
    learning_count: int
    review_count: int
    mastered_count: int
    due_today: int
    overdue_count: int
    total_reviews: int
    positive_reviews: int
    accuracy: float | None


@dataclass(frozen=True)
class ForecastDay:
    """Previsão de cards pendentes para um dia futuro (ou Hoje com atrasados)."""

    day: date
    offset_days: int
    due_count: int
    overdue_count: int
    by_deck: tuple[tuple[str, int], ...] = ()

    @property
    def total_count(self) -> int:
        return self.due_count + self.overdue_count


@dataclass(frozen=True)
class StudyTimeSlice:
    """Bloco deduplicado de tempo de estudo (Pomodoro ou atividade passiva não sobreposta)."""

    day: date
    duration_seconds: int
    subject: str
    is_general: bool
    source: str  # "pomodoro" | "active"


@dataclass(frozen=True)
class ReadinessMetrics:
    """Métricas de prontidão (acerto vs meta, concluídos hoje, pendentes e estimativa)."""

    accuracy_pct: float | None
    target_pct: int
    delta_from_target: float | None
    done_today: int
    due_today: int
    estimated_minutes: int
    status: str  # "above" | "on" | "below" | "empty"
    period_reviews: int = 0


@dataclass(frozen=True)
class WeeklyDay:
    """Estado de atividade de um dia da semana local (segunda a domingo)."""

    date: date
    weekday_index: int  # 0=Mon .. 6=Sun
    active: bool
    is_today: bool
    focus_seconds: int = 0
    cards_reviewed: int = 0


@dataclass(frozen=True)
class WeeklyConsistency:
    """Consistência dos 7 dias da semana local atual."""

    days: tuple[WeeklyDay, ...]
    active_days: int


@dataclass(frozen=True)
class ForecastSummary:
    """Resumo numérico independente de idioma para a previsão de revisões."""

    today_count: int
    tomorrow_count: int
    rest_count: int
    peak_date: date | None
    peak_count: int
    horizon_days: int
    total_upcoming: int
    has_peak: bool


@dataclass(frozen=True)
class StudyDashboardData:
    """Snapshot consolidado para renderização do painel de estatísticas."""

    today: date
    period_days: int | None
    period_focus_minutes: int
    period_focus_sessions: int
    period_reviews: int
    period_accuracy: float | None
    due_today_total: int
    overdue_total: int
    total_all_time_reviews: int
    heatmap: HeatmapSeries
    subjects: tuple[SubjectStat, ...]
    deck_mastery: tuple[DeckMasteryStat, ...]
    forecast: tuple[ForecastDay, ...]
    period_pomodoro_seconds: int = 0
    period_active_seconds: int = 0
    readiness: ReadinessMetrics | None = None
    weekly: WeeklyConsistency | None = None
    forecast_summary: ForecastSummary | None = None


def local_timezone(tz: tzinfo | None = None) -> tzinfo:
    """Retorna o timezone fornecido ou o fuso horário local atual do sistema."""
    if tz is not None:
        return tz
    return datetime.now().astimezone().tzinfo or timezone.utc


def local_today(tz: tzinfo | None = None) -> date:
    """Retorna a data atual no fuso horário local."""
    return datetime.now(local_timezone(tz)).date()


def to_local_date(
    value: date | datetime | str | None,
    *,
    tz: tzinfo | None = None,
    assume_utc_if_naive: bool = False,
) -> date | None:
    """Converte `date`, `datetime` ou string ISO para `datetime.date` no fuso local."""
    if value is None:
        return None
    if isinstance(value, datetime):
        target_tz = local_timezone(tz)
        if value.tzinfo is None:
            if assume_utc_if_naive:
                return value.replace(tzinfo=timezone.utc).astimezone(target_tz).date()
            return value.date()
        return value.astimezone(target_tz).date()
    if isinstance(value, date):
        return value

    raw = str(value).strip()
    if not raw:
        return None
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None
    return to_local_date(parsed, tz=tz, assume_utc_if_naive=assume_utc_if_naive)


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _pomodoro_local_date(entry: Any, *, tz: tzinfo | None = None) -> date | None:
    # Prioriza timestamp com offset (evita inconsistência se o relógio/fuso mudou),
    # caindo para o campo `date` local já persistido.
    ts = _field(entry, "timestamp", None)
    if isinstance(ts, datetime):
        return to_local_date(ts, tz=tz)
    if isinstance(ts, str) and ts.strip() and ("+" in ts[10:] or "-" in ts[10:] or ts.endswith("Z")):
        resolved = to_local_date(ts, tz=tz)
        if resolved is not None:
            return resolved
    raw_date = _field(entry, "date", None)
    if raw_date is not None:
        resolved = to_local_date(raw_date, tz=tz)
        if resolved is not None:
            return resolved
    return to_local_date(ts, tz=tz)


def _pomodoro_minutes(entry: Any) -> int:
    mins = _field(entry, "duration_minutes", None)
    if mins is not None:
        try:
            return max(0, int(mins))
        except (TypeError, ValueError):
            return 0
    secs = _field(entry, "duration_seconds", 0)
    try:
        return max(0, int(round(float(secs) / 60.0)))
    except (TypeError, ValueError):
        return 0


def _review_local_date(event: Any, *, tz: tzinfo | None = None) -> date | None:
    raw = _field(event, "reviewed_at", None)
    if raw is None:
        raw = _field(event, "timestamp", None)
    return to_local_date(raw, tz=tz, assume_utc_if_naive=True)


def _is_positive_rating(rating: Any) -> bool:
    return str(rating or "").strip().lower() in _POSITIVE_RATINGS


def _discrete_level(value: float, max_value: float, *, floor_scale: float) -> int:
    """Mapeia um valor positivo para um degrau discreto `0..4` suave."""
    if value <= 0.0:
        return 0
    denom = max(max_value, floor_scale)
    ratio = min(1.0, value / denom)
    if ratio <= 0.25:
        return 1
    if ratio <= 0.50:
        return 2
    if ratio <= 0.78:
        return 3
    return 4


def _compute_streaks(active_dates: set[date], end_date: date) -> tuple[int, int]:
    """Calcula `(current_streak, longest_streak)` a partir das datas ativas <= `end_date`."""
    valid = sorted(d for d in active_dates if d <= end_date)
    if not valid:
        return 0, 0

    longest = 1
    run = 1
    for idx in range(1, len(valid)):
        if valid[idx] == valid[idx - 1] + timedelta(days=1):
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    # Sequência atual: mantém ativa se estudou hoje OU ontem (ainda pode estudar hoje)
    anchor: date | None = None
    if end_date in active_dates:
        anchor = end_date
    elif (end_date - timedelta(days=1)) in active_dates:
        anchor = end_date - timedelta(days=1)

    current = 0
    if anchor is not None:
        cursor = anchor
        while cursor in active_dates:
            current += 1
            cursor -= timedelta(days=1)

    return current, longest


def _parse_local_datetime(value: Any, *, tz: tzinfo | None = None) -> datetime | None:
    if value is None:
        return None
    target_tz = local_timezone(tz)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=target_tz)
        return value.astimezone(target_tz)
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=target_tz)
    return parsed.astimezone(target_tz)


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[tuple[float, float]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e:
            merged[-1] = (prev_s, max(prev_e, end))
        else:
            merged.append((start, end))
    return merged


def _subtract_intervals(
    start: float,
    end: float,
    blocked: list[tuple[float, float]],
) -> float:
    """Retorna quantos segundos de `[start, end]` NÃO se sobrepõem a `blocked`."""
    if end <= start:
        return 0.0
    if not blocked:
        return end - start
    remaining = 0.0
    cursor = start
    for b_start, b_end in blocked:
        if b_end <= cursor:
            continue
        if b_start >= end:
            break
        if b_start > cursor:
            remaining += b_start - cursor
        cursor = max(cursor, b_end)
        if cursor >= end:
            break
    if cursor < end:
        remaining += end - cursor
    return remaining


def _resolve_subject_name(entry: Any) -> tuple[str, bool]:
    """Retorna `(nome_normalizado, is_general)` para uma sessão de estudo."""
    explicit = str(_field(entry, "subject", "") or "").strip()
    target = str(_field(entry, "target", "") or "").strip()
    note_path = str(_field(entry, "note_path", "") or "").strip()
    raw = extract_subject(target or note_path, explicit)
    if raw.casefold() in _GENERAL_ALIASES:
        return DEFAULT_TARGET, True
    return raw, False


def deduplicate_study_time(
    pomodoro_entries: Iterable[Any],
    activity_entries: Iterable[Any] = (),
    *,
    tz: tzinfo | None = None,
) -> tuple[list[StudyTimeSlice], int, int]:
    """Combina sessões de Pomodoro e atividade automática sem dupla contagem de sobreposições.

    Retorna `(slices_deduplicados, total_pomodoro_seconds, total_active_non_overlap_seconds)`.
    """
    slices: list[StudyTimeSlice] = []
    pomo_intervals: list[tuple[float, float]] = []
    pomo_total_s = 0

    for entry in pomodoro_entries:
        mins = _pomodoro_minutes(entry)
        if mins <= 0:
            continue
        day = _pomodoro_local_date(entry, tz=tz)
        if day is None:
            continue
        secs = mins * 60
        pomo_total_s += secs
        name, is_general = _resolve_subject_name(entry)
        slices.append(
            StudyTimeSlice(
                day=day,
                duration_seconds=secs,
                subject=name,
                is_general=is_general,
                source="pomodoro",
            )
        )
        end_dt = _parse_local_datetime(_field(entry, "timestamp", None), tz=tz)
        if end_dt is not None:
            end_epoch = end_dt.timestamp()
            pomo_intervals.append((end_epoch - float(secs), end_epoch))

    merged_pomo = _merge_intervals(pomo_intervals)
    active_non_overlap_s = 0

    for seg in activity_entries:
        try:
            dur = int(_field(seg, "duration_seconds", 0) or 0)
        except (TypeError, ValueError):
            dur = 0
        if dur <= 0:
            continue
        start_dt = _parse_local_datetime(_field(seg, "start_ts", None), tz=tz)
        end_dt = _parse_local_datetime(_field(seg, "end_ts", None), tz=tz)
        day = (
            start_dt.date()
            if start_dt is not None
            else to_local_date(_field(seg, "date", None), tz=tz)
        )
        if day is None:
            continue

        if start_dt is not None and end_dt is not None and end_dt > start_dt:
            free_s = int(round(_subtract_intervals(start_dt.timestamp(), end_dt.timestamp(), merged_pomo)))
            effective_s = min(dur, max(0, free_s))
        else:
            effective_s = dur

        if effective_s <= 0:
            continue
        active_non_overlap_s += effective_s
        name, is_general = _resolve_subject_name(seg)
        slices.append(
            StudyTimeSlice(
                day=day,
                duration_seconds=effective_s,
                subject=name,
                is_general=is_general,
                source="active",
            )
        )

    return slices, pomo_total_s, active_non_overlap_s


ACTIVE_MIN_FOCUS_SECONDS = 30


def is_study_day_active(focus_seconds: int, review_count: int) -> bool:
    """Regra única de dia ativo compartilhada entre heatmap e constância semanal."""
    return (int(focus_seconds) >= ACTIVE_MIN_FOCUS_SECONDS) or (int(review_count) > 0)


def allocate_integer_percentages(weights: Iterable[float]) -> list[int]:
    """Converte pesos positivos em percentuais inteiros que somam exatamente 100 (maior resto)."""
    vals = [max(0.0, float(w)) for w in weights]
    total = sum(vals)
    if not vals or total <= 0.0:
        return [0 for _ in vals]
    exact = [(v / total) * 100.0 for v in vals]
    floors = [int(math.floor(x)) for x in exact]
    remainder = 100 - sum(floors)
    if remainder > 0:
        order = sorted(range(len(vals)), key=lambda i: (-(exact[i] - floors[i]), i))
        for idx in order[:remainder]:
            floors[idx] += 1
    return floors


def build_heatmap_series(
    end_date: date,
    days: int,
    pomodoro_entries: Iterable[Any],
    review_events: Iterable[Any],
    *,
    activity_entries: Iterable[Any] = (),
    tz: tzinfo | None = None,
) -> HeatmapSeries:
    """Constrói a série diária do heatmap e calcula streaks em horário local."""
    span = max(1, int(days))
    start_date = end_date - timedelta(days=span - 1)

    focus_seconds_by_day: dict[date, int] = {}
    reviews_by_day: dict[date, int] = {}

    slices, _, _ = deduplicate_study_time(pomodoro_entries, activity_entries, tz=tz)
    for sl in slices:
        if sl.day > end_date or sl.duration_seconds <= 0:
            continue
        focus_seconds_by_day[sl.day] = focus_seconds_by_day.get(sl.day, 0) + sl.duration_seconds

    focus_by_day: dict[date, int] = {
        d: max(1, int(round(secs / 60.0))) if secs >= ACTIVE_MIN_FOCUS_SECONDS else 0
        for d, secs in focus_seconds_by_day.items()
    }

    for event in review_events:
        day = _review_local_date(event, tz=tz)
        if day is None or day > end_date:
            continue
        reviews_by_day[day] = reviews_by_day.get(day, 0) + 1

    candidate_dates = set(focus_seconds_by_day.keys()) | set(reviews_by_day.keys())
    all_active_dates = {
        d
        for d in candidate_dates
        if is_study_day_active(focus_seconds_by_day.get(d, 0), reviews_by_day.get(d, 0))
    }
    current_streak, longest_streak = _compute_streaks(all_active_dates, end_date)

    window_dates = [start_date + timedelta(days=i) for i in range(span)]
    max_focus = max((focus_by_day.get(d, 0) for d in window_dates), default=0)
    max_reviews = max((reviews_by_day.get(d, 0) for d in window_dates), default=0)
    # Pontuação combinada: 1 min de foco ~ 1 ponto, 1 revisão ~ 1.5 pontos
    max_combined = max(
        (focus_by_day.get(d, 0) + reviews_by_day.get(d, 0) * 1.5 for d in window_dates),
        default=0.0,
    )

    items: list[HeatmapDay] = []
    active_days = 0
    total_focus = 0
    total_reviews = 0
    for day in window_dates:
        secs = focus_seconds_by_day.get(day, 0)
        mins = focus_by_day.get(day, 0)
        revs = reviews_by_day.get(day, 0)
        if is_study_day_active(secs, revs):
            active_days += 1
        total_focus += mins
        total_reviews += revs
        combined_score = mins + revs * 1.5
        items.append(
            HeatmapDay(
                day=day,
                focus_minutes=mins,
                review_count=revs,
                level_combined=_discrete_level(combined_score, max_combined, floor_scale=60.0),
                level_focus=_discrete_level(float(mins), float(max_focus), floor_scale=60.0),
                level_reviews=_discrete_level(float(revs), float(max_reviews), floor_scale=25.0),
            )
        )

    return HeatmapSeries(
        days=tuple(items),
        current_streak=current_streak,
        longest_streak=longest_streak,
        active_days=active_days,
        total_focus_minutes=total_focus,
        total_reviews=total_reviews,
    )


def build_subject_breakdown(
    pomodoro_entries: Iterable[Any],
    period_days: int | None = None,
    *,
    activity_entries: Iterable[Any] = (),
    end_date: date | None = None,
    tz: tzinfo | None = None,
) -> list[SubjectStat]:
    """Agrega tempo de estudo (Pomodoro + ativo deduplicado) por pasta/matéria."""
    ref_end = end_date if end_date is not None else local_today(tz)
    start_date = (
        ref_end - timedelta(days=max(1, int(period_days)) - 1)
        if period_days is not None
        else None
    )

    slices, _, _ = deduplicate_study_time(pomodoro_entries, activity_entries, tz=tz)

    # key: (is_general, casefold_name) -> [display_name, is_general, seconds, sessions]
    buckets: dict[tuple[bool, str], list[Any]] = {}

    for sl in slices:
        if sl.duration_seconds <= 0:
            continue
        if start_date is not None and not (start_date <= sl.day <= ref_end):
            continue
        key = (sl.is_general, "" if sl.is_general else sl.subject.casefold())
        bucket = buckets.get(key)
        sess_inc = 1 if sl.source == "pomodoro" else 0
        if bucket is None:
            buckets[key] = [sl.subject, sl.is_general, sl.duration_seconds, sess_inc]
        else:
            bucket[2] += sl.duration_seconds
            bucket[3] += sess_inc

    eligible = [b for b in buckets.values() if int(b[2]) >= ACTIVE_MIN_FOCUS_SECONDS]
    if not eligible:
        return []

    eligible.sort(key=lambda b: (-int(b[2]), bool(b[1]), str(b[0]).casefold()))
    eligible_total = sum(int(b[2]) for b in eligible)

    # Arredondamento por maior resto em décimos de ponto percentual (soma exata 100.0)
    exact_tenths = [(int(b[2]) / eligible_total) * 1000.0 for b in eligible]
    tenths = [int(math.floor(x)) for x in exact_tenths]
    rem_tenths = 1000 - sum(tenths)
    if rem_tenths > 0:
        order = sorted(range(len(eligible)), key=lambda i: (-(exact_tenths[i] - tenths[i]), i))
        for idx in order[:rem_tenths]:
            tenths[idx] += 1

    return [
        SubjectStat(
            subject=str(b[0]),
            is_general=bool(b[1]),
            focus_seconds=int(b[2]),
            focus_minutes=max(1, int(round(int(b[2]) / 60.0))),
            session_count=int(b[3]),
            percent=round(tenths[idx] / 10.0, 1),
        )
        for idx, b in enumerate(eligible)
    ]


def _extract_cards_for_decks(
    decks: Iterable[Any],
    cards: Iterable[Any] | None,
) -> tuple[list[tuple[int, str]], list[Any]]:
    deck_list: list[tuple[int, str]] = []
    collected_cards: list[Any] = list(cards) if cards is not None else []
    deck_ids_seen: set[int] = set()

    for idx, deck in enumerate(decks, start=1):
        did = _field(deck, "id", idx)
        try:
            deck_id = int(did)
        except (TypeError, ValueError):
            deck_id = idx
        name = str(_field(deck, "name", "") or f"Deck {deck_id}").strip()
        if deck_id not in deck_ids_seen:
            deck_ids_seen.add(deck_id)
            deck_list.append((deck_id, name))
        if cards is None:
            embedded = _field(deck, "cards", None)
            if embedded:
                for c in embedded:
                    collected_cards.append(c)
    return deck_list, collected_cards


def build_deck_mastery(
    decks: Iterable[Any],
    review_events: Iterable[Any],
    period_days: int | None = None,
    *,
    cards: Iterable[Any] | None = None,
    today: date | None = None,
    tz: tzinfo | None = None,
) -> list[DeckMasteryStat]:
    """Calcula taxa de acerto, distribuição por estágio e pendências por baralho."""
    ref_today = today if today is not None else local_today(tz)
    start_date = (
        ref_today - timedelta(days=max(1, int(period_days)) - 1)
        if period_days is not None
        else None
    )

    deck_list, all_cards = _extract_cards_for_decks(decks, cards)
    if not deck_list:
        return []

    # Estágios por deck_id
    counts: dict[int, dict[str, int]] = {
        did: {
            "total": 0,
            "new": 0,
            "learning": 0,
            "review": 0,
            "mastered": 0,
            "due_today": 0,
            "overdue": 0,
        }
        for did, _ in deck_list
    }

    for card in all_cards:
        did_raw = _field(card, "deck_id", None)
        if did_raw is None:
            continue
        try:
            did = int(did_raw)
        except (TypeError, ValueError):
            continue
        bucket = counts.get(did)
        if bucket is None:
            continue

        state = str(_field(card, "state", STATE_NEW) or STATE_NEW)
        try:
            interval = float(_field(card, "interval", 0.0) or 0.0)
        except (TypeError, ValueError):
            interval = 0.0
        due_day = to_local_date(
            _field(card, "due_at", None),
            tz=tz,
            assume_utc_if_naive=True,
        )

        bucket["total"] += 1
        if state == STATE_NEW:
            bucket["new"] += 1
            bucket["due_today"] += 1
        elif state in (STATE_LEARNING, STATE_RELEARNING):
            bucket["learning"] += 1
            if due_day is None or due_day <= ref_today:
                bucket["due_today"] += 1
                if due_day is not None and due_day < ref_today:
                    bucket["overdue"] += 1
        elif state == STATE_REVIEW:
            if interval >= CONSOLIDATED_INTERVAL_DAYS:
                bucket["mastered"] += 1
            else:
                bucket["review"] += 1
            if due_day is not None and due_day <= ref_today:
                bucket["due_today"] += 1
                if due_day < ref_today:
                    bucket["overdue"] += 1
        else:
            bucket["learning"] += 1

    # Revisões por deck_id dentro do período
    rev_totals: dict[int, list[int]] = {did: [0, 0] for did, _ in deck_list}
    for event in review_events:
        did_raw = _field(event, "deck_id", None)
        if did_raw is None:
            continue
        try:
            did = int(did_raw)
        except (TypeError, ValueError):
            continue
        if did not in rev_totals:
            continue
        day = _review_local_date(event, tz=tz)
        if day is None:
            continue
        if start_date is not None and not (start_date <= day <= ref_today):
            continue
        rev_totals[did][0] += 1
        if _is_positive_rating(_field(event, "rating", "")):
            rev_totals[did][1] += 1

    results: list[DeckMasteryStat] = []
    for did, name in deck_list:
        c = counts[did]
        total_rev, pos_rev = rev_totals[did]
        accuracy = round((pos_rev / total_rev) * 100.0, 1) if total_rev > 0 else None
        results.append(
            DeckMasteryStat(
                deck_id=did,
                deck_name=name,
                total_cards=c["total"],
                new_count=c["new"],
                learning_count=c["learning"],
                review_count=c["review"],
                mastered_count=c["mastered"],
                due_today=c["due_today"],
                overdue_count=c["overdue"],
                total_reviews=total_rev,
                positive_reviews=pos_rev,
                accuracy=accuracy,
            )
        )

    results.sort(
        key=lambda item: (
            -item.due_today,
            -item.total_reviews,
            -item.total_cards,
            item.deck_name.casefold(),
        )
    )
    return results


def build_due_forecast(
    decks: Iterable[Any],
    today: date,
    horizon_days: int = 14,
    *,
    cards: Iterable[Any] | None = None,
    tz: tzinfo | None = None,
) -> list[ForecastDay]:
    """Calcula a previsão diária de pendências pelos próximos `horizon_days` dias.

    No dia 0 (`today`), `overdue_count` separa atrasados (`state != 'new'` e `due < today`)
    de `due_count` (novos + vencendo exatamente hoje).
    """
    horizon = max(1, int(horizon_days))
    deck_list, all_cards = _extract_cards_for_decks(decks, cards)
    deck_names = {did: name for did, name in deck_list}

    due_counts = [0] * horizon
    overdue_today = 0
    by_deck_per_offset: list[dict[str, int]] = [{} for _ in range(horizon)]

    for card in all_cards:
        did_raw = _field(card, "deck_id", None)
        deck_name = str(_field(card, "deck_name", "") or "").strip()
        if not deck_name and did_raw is not None:
            try:
                deck_name = deck_names.get(int(did_raw), "")
            except (TypeError, ValueError):
                deck_name = ""
        if not deck_name:
            deck_name = DEFAULT_TARGET

        state = str(_field(card, "state", STATE_NEW) or STATE_NEW)
        due_day = to_local_date(
            _field(card, "due_at", None),
            tz=tz,
            assume_utc_if_naive=True,
        )

        if state == STATE_NEW or due_day is None or due_day <= today:
            is_overdue = state != STATE_NEW and due_day is not None and due_day < today
            if is_overdue:
                overdue_today += 1
            else:
                due_counts[0] += 1
            by_deck_per_offset[0][deck_name] = by_deck_per_offset[0].get(deck_name, 0) + 1
        else:
            offset = (due_day - today).days
            if 1 <= offset < horizon:
                due_counts[offset] += 1
                by_deck_per_offset[offset][deck_name] = (
                    by_deck_per_offset[offset].get(deck_name, 0) + 1
                )

    forecast: list[ForecastDay] = []
    for offset in range(horizon):
        ranked_decks = tuple(
            sorted(
                by_deck_per_offset[offset].items(),
                key=lambda item: (-item[1], item[0].casefold()),
            )
        )
        forecast.append(
            ForecastDay(
                day=today + timedelta(days=offset),
                offset_days=offset,
                due_count=due_counts[offset],
                overdue_count=overdue_today if offset == 0 else 0,
                by_deck=ranked_decks,
            )
        )
    return forecast


DEFAULT_SECONDS_PER_CARD = 45.0


def build_readiness_metrics(
    review_events: Iterable[Any],
    decks: Iterable[Any],
    today: date,
    target_pct: int = 90,
    period_days: int | None = 30,
    *,
    cards: Iterable[Any] | None = None,
    seconds_per_card: float | None = None,
    tz: tzinfo | None = None,
) -> ReadinessMetrics:
    """Calcula prontidão (taxa de acerto vs meta, feitos hoje, pendentes e tempo estimado)."""
    start_date = (
        today - timedelta(days=max(1, int(period_days)) - 1)
        if period_days is not None
        else None
    )
    period_reviews = 0
    period_positive = 0
    done_today = 0

    for event in review_events:
        day = _review_local_date(event, tz=tz)
        if day is None or day > today:
            continue
        if day == today:
            done_today += 1
        if start_date is None or day >= start_date:
            period_reviews += 1
            if _is_positive_rating(_field(event, "rating", "")):
                period_positive += 1

    if period_reviews > 0:
        accuracy_pct: float | None = round((period_positive / period_reviews) * 100.0, 1)
        delta: float | None = round(accuracy_pct - float(target_pct), 1)
        if accuracy_pct > target_pct:
            status = "above"
        elif accuracy_pct == target_pct:
            status = "on"
        else:
            status = "below"
    else:
        accuracy_pct = None
        delta = None
        status = "empty"

    if cards is not None:
        fc = build_due_forecast(decks, today, horizon_days=1, cards=cards, tz=tz)
        due_today = fc[0].total_count if fc else 0
    else:
        due_today = 0
        for d in decks:
            val = _field(d, "due_total", None)
            if val is not None:
                due_today += max(0, int(val))
            else:
                due_today += (
                    max(0, int(_field(d, "new_count", 0) or 0))
                    + max(0, int(_field(d, "learning_count", 0) or 0))
                    + max(0, int(_field(d, "review_count", 0) or 0))
                )

    if due_today <= 0:
        estimated_minutes = 0
    else:
        pace_s = (
            max(10.0, min(300.0, float(seconds_per_card)))
            if seconds_per_card is not None
            else DEFAULT_SECONDS_PER_CARD
        )
        estimated_minutes = max(1, int(math.ceil((due_today * pace_s) / 60.0)))

    return ReadinessMetrics(
        accuracy_pct=accuracy_pct,
        target_pct=int(target_pct),
        delta_from_target=delta,
        done_today=done_today,
        due_today=due_today,
        estimated_minutes=estimated_minutes,
        status=status,
        period_reviews=period_reviews,
    )


def build_weekly_consistency(
    end_date: date,
    pomodoro_entries: Iterable[Any],
    review_events: Iterable[Any],
    activity_entries: Iterable[Any] | None = None,
    *,
    tz: tzinfo | None = None,
) -> WeeklyConsistency:
    """Retorna os 7 dias da semana local atual (segunda a domingo) com atividade real."""
    monday = end_date - timedelta(days=end_date.weekday())
    upper = min(end_date, monday + timedelta(days=6))

    slices, _, _ = deduplicate_study_time(
        pomodoro_entries,
        activity_entries if activity_entries is not None else (),
        tz=tz,
    )
    focus_by_day: dict[date, int] = {}
    for sl in slices:
        if monday <= sl.day <= upper and sl.duration_seconds > 0:
            focus_by_day[sl.day] = focus_by_day.get(sl.day, 0) + sl.duration_seconds

    reviews_by_day: dict[date, int] = {}
    for event in review_events:
        day = _review_local_date(event, tz=tz)
        if day is not None and monday <= day <= upper:
            reviews_by_day[day] = reviews_by_day.get(day, 0) + 1

    days: list[WeeklyDay] = []
    active_days = 0
    for idx in range(7):
        d = monday + timedelta(days=idx)
        focus_s = focus_by_day.get(d, 0)
        rev_count = reviews_by_day.get(d, 0)
        is_active = is_study_day_active(focus_s, rev_count)
        if is_active:
            active_days += 1
        days.append(
            WeeklyDay(
                date=d,
                weekday_index=idx,
                active=is_active,
                is_today=(d == end_date),
                focus_seconds=focus_s,
                cards_reviewed=rev_count,
            )
        )

    return WeeklyConsistency(days=tuple(days), active_days=active_days)


def build_forecast_summary(forecast_days: Iterable[ForecastDay]) -> ForecastSummary:
    """Resume a previsão de revisões de forma neutra para formatação localizada."""
    days = list(forecast_days)
    if not days:
        return ForecastSummary(
            today_count=0,
            tomorrow_count=0,
            rest_count=0,
            peak_date=None,
            peak_count=0,
            horizon_days=0,
            total_upcoming=0,
            has_peak=False,
        )

    today_count = days[0].total_count
    tomorrow_count = days[1].total_count if len(days) >= 2 else 0
    rest_count = sum(d.total_count for d in days[2:])
    total_upcoming = tomorrow_count + rest_count

    peak_day: ForecastDay | None = None
    for d in days:
        if d.total_count <= 0:
            continue
        if peak_day is None or d.total_count > peak_day.total_count:
            peak_day = d

    return ForecastSummary(
        today_count=today_count,
        tomorrow_count=tomorrow_count,
        rest_count=rest_count,
        peak_date=peak_day.day if peak_day is not None else None,
        peak_count=peak_day.total_count if peak_day is not None else 0,
        horizon_days=len(days),
        total_upcoming=total_upcoming,
        has_peak=peak_day is not None and peak_day.total_count > 0,
    )


def build_study_dashboard(
    pomodoro_entries: Iterable[Any],
    decks: Iterable[Any],
    cards: Iterable[Any],
    review_events: Iterable[Any],
    *,
    activity_entries: Iterable[Any] = (),
    period_days: int | None = 30,
    heatmap_days: int = 140,
    forecast_days: int = 14,
    today: date | None = None,
    tz: tzinfo | None = None,
) -> StudyDashboardData:
    """Agrega todas as métricas do painel de estatísticas em uma única passagem."""
    ref_today = today if today is not None else local_today(tz)
    pomo_list = list(pomodoro_entries)
    act_list = list(activity_entries)
    deck_list = list(decks)
    card_list = list(cards)
    rev_list = list(review_events)

    start_date = (
        ref_today - timedelta(days=max(1, int(period_days)) - 1)
        if period_days is not None
        else None
    )

    slices, _, _ = deduplicate_study_time(pomo_list, act_list, tz=tz)
    period_pomodoro_seconds = 0
    period_active_seconds = 0
    period_focus_sessions = 0
    for sl in slices:
        if sl.duration_seconds <= 0 or sl.day > ref_today:
            continue
        if start_date is None or sl.day >= start_date:
            if sl.source == "pomodoro":
                period_pomodoro_seconds += sl.duration_seconds
                period_focus_sessions += 1
            else:
                period_active_seconds += sl.duration_seconds

    total_period_s = period_pomodoro_seconds + period_active_seconds
    period_focus_minutes = (
        max(1, int(round(total_period_s / 60.0))) if total_period_s >= 30 else 0
    )

    period_reviews = 0
    period_positive = 0
    for event in rev_list:
        day = _review_local_date(event, tz=tz)
        if day is None or day > ref_today:
            continue
        if start_date is None or day >= start_date:
            period_reviews += 1
            if _is_positive_rating(_field(event, "rating", "")):
                period_positive += 1

    period_accuracy = (
        round((period_positive / period_reviews) * 100.0, 1) if period_reviews > 0 else None
    )

    heatmap = build_heatmap_series(
        ref_today,
        heatmap_days,
        pomo_list,
        rev_list,
        activity_entries=act_list,
        tz=tz,
    )
    subjects = tuple(
        build_subject_breakdown(
            pomo_list,
            period_days=period_days,
            activity_entries=act_list,
            end_date=ref_today,
            tz=tz,
        )
    )
    mastery = tuple(
        build_deck_mastery(
            deck_list,
            rev_list,
            period_days=period_days,
            cards=card_list,
            today=ref_today,
            tz=tz,
        )
    )
    forecast = tuple(
        build_due_forecast(
            deck_list,
            ref_today,
            horizon_days=forecast_days,
            cards=card_list,
            tz=tz,
        )
    )

    due_today_total = forecast[0].total_count if forecast else 0
    overdue_total = forecast[0].overdue_count if forecast else 0

    readiness = build_readiness_metrics(
        rev_list,
        deck_list,
        ref_today,
        target_pct=90,
        period_days=period_days,
        cards=card_list,
        tz=tz,
    )
    weekly = build_weekly_consistency(
        ref_today,
        pomo_list,
        rev_list,
        activity_entries=act_list,
        tz=tz,
    )
    forecast_summary = build_forecast_summary(forecast)

    return StudyDashboardData(
        today=ref_today,
        period_days=period_days,
        period_focus_minutes=period_focus_minutes,
        period_focus_sessions=period_focus_sessions,
        period_reviews=period_reviews,
        period_accuracy=period_accuracy,
        due_today_total=due_today_total,
        overdue_total=overdue_total,
        total_all_time_reviews=len(rev_list),
        heatmap=heatmap,
        subjects=subjects,
        deck_mastery=mastery,
        forecast=forecast,
        period_pomodoro_seconds=period_pomodoro_seconds,
        period_active_seconds=period_active_seconds,
        readiness=readiness,
        weekly=weekly,
        forecast_summary=forecast_summary,
    )
