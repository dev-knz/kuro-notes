"""Algoritmo de repetição espaçada SM-2 (estilo Anki) em Python puro."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from typing import TypeVar

STATE_NEW = "new"
STATE_LEARNING = "learning"
STATE_REVIEW = "review"
STATE_RELEARNING = "relearning"
CARD_STATES: tuple[str, ...] = (
    STATE_NEW,
    STATE_LEARNING,
    STATE_REVIEW,
    STATE_RELEARNING,
)

DEFAULT_EASE_FACTOR = 2.5
MIN_EASE_FACTOR = 1.3
LEARNING_STEPS_MINUTES: tuple[int, ...] = (1, 10)
RELEARNING_STEPS_MINUTES: tuple[int, ...] = (10,)
GRADUATING_INTERVAL_DAYS = 1.0
EASY_INTERVAL_DAYS = 4.0
MINUTES_PER_DAY = 1440.0


class Rating(IntEnum):
    """Os 4 níveis de resposta da revisão de um flashcard."""

    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


RATING_LABELS: dict[Rating, str] = {
    Rating.AGAIN: "Errei",
    Rating.HARD: "Difícil",
    Rating.GOOD: "Bom",
    Rating.EASY: "Fácil",
}

RATING_KEYS: dict[Rating, str] = {
    Rating.AGAIN: "again",
    Rating.HARD: "hard",
    Rating.GOOD: "good",
    Rating.EASY: "easy",
}


def utc_now() -> datetime:
    """Retorna o instante atual em UTC."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime:
    """Normaliza um datetime para timezone UTC."""
    if dt is None:
        return utc_now()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class ScheduleState:
    """Estado de agendamento SM-2 de um cartão."""

    state: str = STATE_NEW
    step: int = 0
    ease_factor: float = DEFAULT_EASE_FACTOR
    interval: float = 0.0
    repetitions: int = 0
    lapses: int = 0
    due_at: datetime | None = None


def _minutes_to_days(minutes: float) -> float:
    return float(minutes) / MINUTES_PER_DAY


def _hard_learning_minutes(steps: tuple[int, ...], step_idx: int) -> int:
    if not steps:
        return 10
    if step_idx == 0 and len(steps) >= 2:
        return max(1, round((steps[0] + steps[1]) / 2))
    clamped = min(max(0, step_idx), len(steps) - 1)
    return steps[clamped]


def schedule_card(
    current: ScheduleState,
    rating: Rating | int,
    *,
    now: datetime | None = None,
) -> ScheduleState:
    """Calcula o próximo estado SM-2 de um cartão dada a avaliação (1..4)."""
    rate = Rating(int(rating))
    ref = ensure_utc(now)
    state = current.state if current.state in CARD_STATES else STATE_NEW
    ease = max(MIN_EASE_FACTOR, float(current.ease_factor or DEFAULT_EASE_FACTOR))
    step = max(0, int(current.step))
    reps = max(0, int(current.repetitions))
    lapses = max(0, int(current.lapses))
    next_lapses = lapses + (1 if rate in (Rating.AGAIN, Rating.HARD) else 0)
    prev_ivl = max(0.0, float(current.interval))

    # ------------------------------------------------------------------ #
    # Cartões novos ou em aprendizagem inicial (1 min -> 10 min -> 1 dia) #
    # ------------------------------------------------------------------ #
    if state in (STATE_NEW, STATE_LEARNING):
        cur_step = 0 if state == STATE_NEW else min(step, len(LEARNING_STEPS_MINUTES) - 1)

        if rate == Rating.AGAIN:
            mins = LEARNING_STEPS_MINUTES[0]
            return ScheduleState(
                state=STATE_LEARNING,
                step=0,
                ease_factor=ease,
                interval=_minutes_to_days(mins),
                repetitions=0,
                lapses=next_lapses,
                due_at=ref + timedelta(minutes=mins),
            )

        if rate == Rating.HARD:
            mins = _hard_learning_minutes(LEARNING_STEPS_MINUTES, cur_step)
            return ScheduleState(
                state=STATE_LEARNING,
                step=cur_step,
                ease_factor=ease,
                interval=_minutes_to_days(mins),
                repetitions=reps,
                lapses=next_lapses,
                due_at=ref + timedelta(minutes=mins),
            )

        if rate == Rating.GOOD:
            next_step = cur_step + 1
            if next_step < len(LEARNING_STEPS_MINUTES):
                mins = LEARNING_STEPS_MINUTES[next_step]
                return ScheduleState(
                    state=STATE_LEARNING,
                    step=next_step,
                    ease_factor=ease,
                    interval=_minutes_to_days(mins),
                    repetitions=reps,
                    lapses=next_lapses,
                    due_at=ref + timedelta(minutes=mins),
                )
            # Gradua para revisão diária
            ivl = GRADUATING_INTERVAL_DAYS
            return ScheduleState(
                state=STATE_REVIEW,
                step=0,
                ease_factor=ease,
                interval=ivl,
                repetitions=1,
                lapses=next_lapses,
                due_at=ref + timedelta(days=ivl),
            )

        # Rating.EASY: graduação imediata com bônus de facilidade
        ivl = EASY_INTERVAL_DAYS
        new_ease = round(ease + 0.15, 4)
        return ScheduleState(
            state=STATE_REVIEW,
            step=0,
            ease_factor=new_ease,
            interval=ivl,
            repetitions=1,
            lapses=next_lapses,
            due_at=ref + timedelta(days=ivl),
        )

    # ------------------------------------------------------------------ #
    # Cartões em reaprendizagem após um lapso                            #
    # ------------------------------------------------------------------ #
    if state == STATE_RELEARNING:
        if rate == Rating.AGAIN:
            mins = RELEARNING_STEPS_MINUTES[0]
            return ScheduleState(
                state=STATE_RELEARNING,
                step=0,
                ease_factor=ease,
                interval=_minutes_to_days(mins),
                repetitions=0,
                lapses=next_lapses,
                due_at=ref + timedelta(minutes=mins),
            )
        if rate == Rating.HARD:
            mins = RELEARNING_STEPS_MINUTES[0]
            return ScheduleState(
                state=STATE_RELEARNING,
                step=0,
                ease_factor=ease,
                interval=_minutes_to_days(mins),
                repetitions=0,
                lapses=next_lapses,
                due_at=ref + timedelta(minutes=mins),
            )
        if rate == Rating.GOOD:
            ivl = GRADUATING_INTERVAL_DAYS
            return ScheduleState(
                state=STATE_REVIEW,
                step=0,
                ease_factor=ease,
                interval=ivl,
                repetitions=1,
                lapses=next_lapses,
                due_at=ref + timedelta(days=ivl),
            )
        ivl = EASY_INTERVAL_DAYS
        return ScheduleState(
            state=STATE_REVIEW,
            step=0,
            ease_factor=round(ease + 0.15, 4),
            interval=ivl,
            repetitions=1,
            lapses=next_lapses,
            due_at=ref + timedelta(days=ivl),
        )

    # ------------------------------------------------------------------ #
    # Cartões graduados em revisão (SM-2)                                #
    # ------------------------------------------------------------------ #
    base_ivl = max(1.0, prev_ivl)

    if rate == Rating.AGAIN:
        mins = RELEARNING_STEPS_MINUTES[0]
        new_ease = round(max(MIN_EASE_FACTOR, ease - 0.20), 4)
        return ScheduleState(
            state=STATE_RELEARNING,
            step=0,
            ease_factor=new_ease,
            interval=_minutes_to_days(mins),
            repetitions=0,
            lapses=next_lapses,
            due_at=ref + timedelta(minutes=mins),
        )

    if rate == Rating.HARD:
        new_ease = round(max(MIN_EASE_FACTOR, ease - 0.15), 4)
        ivl = float(max(int(round(base_ivl)) + 1, round(base_ivl * 1.2)))
        return ScheduleState(
            state=STATE_REVIEW,
            step=0,
            ease_factor=new_ease,
            interval=ivl,
            repetitions=reps + 1,
            lapses=next_lapses,
            due_at=ref + timedelta(days=ivl),
        )

    if rate == Rating.GOOD:
        if reps <= 0:
            ivl = 1.0
        elif reps == 1:
            ivl = 6.0
        else:
            ivl = float(max(int(round(base_ivl)) + 1, round(base_ivl * ease)))
        return ScheduleState(
            state=STATE_REVIEW,
            step=0,
            ease_factor=round(ease, 4),
            interval=ivl,
            repetitions=reps + 1,
            lapses=lapses,
            due_at=ref + timedelta(days=ivl),
        )

    # Rating.EASY em revisão
    new_ease = round(ease + 0.15, 4)
    if reps <= 0:
        good_ivl = 1.0
    elif reps == 1:
        good_ivl = 6.0
    else:
        good_ivl = float(max(int(round(base_ivl)) + 1, round(base_ivl * ease)))
    easy_ivl = float(max(int(round(good_ivl)) + 1, round(good_ivl * 1.3), int(EASY_INTERVAL_DAYS)))
    return ScheduleState(
        state=STATE_REVIEW,
        step=0,
        ease_factor=new_ease,
        interval=easy_ivl,
        repetitions=reps + 1,
        lapses=lapses,
        due_at=ref + timedelta(days=easy_ivl),
    )


def format_interval(interval_days: float) -> str:
    """Formata um intervalo em dias para exibição curta nos botões de resposta."""
    days = max(0.0, float(interval_days))
    if days < (60.0 / MINUTES_PER_DAY):
        mins = max(1, round(days * MINUTES_PER_DAY))
        return f"{mins} min"
    if days < 1.0:
        hours = max(1, round(days * 24.0))
        return f"{hours} h"
    whole_days = max(1, round(days))
    if whole_days < 30:
        return "1 dia" if whole_days == 1 else f"{whole_days} dias"
    if whole_days < 365:
        months = round(whole_days / 30.0, 1)
        if months.is_integer():
            m = int(months)
            return "1 mês" if m == 1 else f"{m} meses"
        return f"{str(months).replace('.', ',')} meses"
    years = round(whole_days / 365.0, 1)
    if years.is_integer():
        y = int(years)
        return "1 ano" if y == 1 else f"{y} anos"
    return f"{str(years).replace('.', ',')} anos"


def preview_intervals(
    current: ScheduleState,
    *,
    now: datetime | None = None,
) -> dict[Rating, str]:
    """Calcula o rótulo do próximo intervalo previsto para cada botão (1..4)."""
    ref = ensure_utc(now)
    return {
        rating: format_interval(schedule_card(current, rating, now=ref).interval)
        for rating in Rating
    }


_CardT = TypeVar("_CardT")


def shuffle_study_queue(
    cards: Sequence[_CardT],
    *,
    preserve_priority: bool = True,
    rng: random.Random | None = None,
) -> list[_CardT]:
    """Embaralha uma fila de estudo de flashcards.

    Quando `preserve_priority=True` (padrão), mantém a prioridade SM-2
    (aprendendo/reaprendendo -> revisão vencida -> novos) embaralhando os
    cartões dentro de cada faixa com `random.shuffle` (ou `rng.shuffle`).
    Quando `preserve_priority=False`, faz mistura completa de toda a fila.
    """
    items = list(cards)
    if len(items) <= 1:
        return items
    shuffler = rng.shuffle if rng is not None else random.shuffle
    if not preserve_priority:
        shuffler(items)
        return items

    learning: list[_CardT] = []
    review: list[_CardT] = []
    new_cards: list[_CardT] = []
    for item in items:
        state = getattr(item, "state", STATE_NEW)
        if state in (STATE_LEARNING, STATE_RELEARNING):
            learning.append(item)
        elif state == STATE_REVIEW:
            review.append(item)
        else:
            new_cards.append(item)

    shuffler(learning)
    shuffler(review)
    shuffler(new_cards)
    return learning + review + new_cards

