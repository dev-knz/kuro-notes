"""Testes unitários do rastreador automático de estudo (idle-aware) e deduplicação com Pomodoro."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from mdnotes.activity_tracker import (
    ACTIVITY_FILENAME,
    DEFAULT_IDLE_TIMEOUT_S,
    ActiveStudyTracker,
)
from mdnotes.pomodoro_log import METADATA_DIR_NAME, PomodoroSession
from mdnotes.study_stats import (
    build_study_dashboard,
    build_subject_breakdown,
    deduplicate_study_time,
)


class _MockClock:
    def __init__(self, initial: datetime) -> None:
        self.now = initial

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


class ActiveStudyTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tz = timezone(timedelta(hours=-4))

    def test_continuous_activity_and_idle_pause_not_counted(self) -> None:
        clock = _MockClock(datetime(2026, 12, 28, 10, 0, 0, tzinfo=self.tz))
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tracker = ActiveStudyTracker(ws, idle_timeout_s=300.0, flush_interval_s=120.0, clock=clock)
            self.assertEqual(tracker.idle_timeout_s, DEFAULT_IDLE_TIMEOUT_S)

            # 10:00:00 -> 10:04:00 (4 min ativos)
            tracker.record_activity("lei8112/artigos")
            clock.advance(120)
            tracker.record_activity("lei8112/artigos")
            clock.advance(120)
            tracker.record_activity("lei8112/artigos")

            # Pausa de 20 minutos (> 300s) — NÃO deve ser somada
            clock.advance(1200)
            acc_after_idle = tracker.record_activity("lei8112/artigos")
            self.assertEqual(acc_after_idle, 0)

            # Mais 3 minutos ativos
            clock.advance(180)
            tracker.record_activity("lei8112/artigos")
            tracker.flush()

            # Reload a partir do disco
            reloaded = ActiveStudyTracker(ws)
            segs = reloaded.list_segments(include_in_memory=False)
            total_s = sum(s.duration_seconds for s in segs)
            self.assertEqual(total_s, 420)  # 4m + 3m = 7m exatos (sem os 20m parados)
            self.assertTrue((ws / METADATA_DIR_NAME / ACTIVITY_FILENAME).resolve().is_file())
            self.assertTrue(all(s.subject == "lei8112" for s in segs))

    def test_window_deactivate_pauses_and_flushes(self) -> None:
        clock = _MockClock(datetime(2026, 12, 28, 14, 0, 0, tzinfo=self.tz))
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tracker = ActiveStudyTracker(ws, idle_timeout_s=300.0, flush_interval_s=300.0, clock=clock)
            tracker.record_activity("redes/tcp")
            clock.advance(90)
            tracker.record_activity("redes/tcp")

            # Janela perde foco -> faz flush de 90s e ignora pings enquanto inativa
            tracker.set_window_active(False)
            clock.advance(60)
            self.assertEqual(tracker.record_activity("redes/tcp"), 0)

            # Recupera foco após 100s -> não soma o tempo fora de foco
            clock.advance(100)
            tracker.set_window_active(True)
            self.assertEqual(tracker.record_activity("redes/tcp"), 0)
            clock.advance(30)
            tracker.record_activity("redes/tcp")
            tracker.flush()

            segs = ActiveStudyTracker(ws).list_segments(include_in_memory=False)
            self.assertEqual(sum(s.duration_seconds for s in segs), 120)

    def test_midnight_crossing_splits_across_local_days(self) -> None:
        clock = _MockClock(datetime(2026, 12, 27, 23, 57, 0, tzinfo=self.tz))
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tracker = ActiveStudyTracker(ws, idle_timeout_s=300.0, flush_interval_s=600.0, clock=clock)
            tracker.record_activity("estatuto/cap1")
            # Avança 4 min (23:57 -> 00:01) — cruza meia-noite local
            clock.advance(240)
            tracker.record_activity("estatuto/cap1")
            # Mais 2 min no dia seguinte (00:01 -> 00:03)
            clock.advance(120)
            tracker.record_activity("estatuto/cap1")
            tracker.flush()

            segs = tracker.list_segments(include_in_memory=False)
            by_day: dict[str, int] = {}
            for s in segs:
                by_day[s.date] = by_day.get(s.date, 0) + s.duration_seconds
            self.assertEqual(by_day["2026-12-27"], 180)  # 23:57 -> 00:00 (3 min)
            self.assertEqual(by_day["2026-12-28"], 180)  # 00:00 -> 00:03 (3 min)

    def test_subject_switch_attributes_time_to_each_subject(self) -> None:
        clock = _MockClock(datetime(2026, 12, 28, 9, 0, 0, tzinfo=self.tz))
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tracker = ActiveStudyTracker(ws, idle_timeout_s=300.0, flush_interval_s=600.0, clock=clock)
            tracker.record_activity("lei8112/titulo1")
            clock.advance(180)
            # Troca para 'redes' após 3 min em 'lei8112'
            tracker.record_activity("redes/roteamento")
            clock.advance(240)
            tracker.record_activity("redes/roteamento")
            tracker.flush()

            subjects = build_subject_breakdown(
                [],
                period_days=7,
                activity_entries=tracker.list_segments(),
                end_date=date(2026, 12, 28),
                tz=self.tz,
            )
            by_subj = {s.subject: s.focus_seconds for s in subjects}
            self.assertEqual(by_subj["lei8112"], 180)
            self.assertEqual(by_subj["redes"], 240)

    def test_pomodoro_deduplication_prevents_double_counting(self) -> None:
        # Pomodoro de 25 min: 10:00:00 .. 10:25:00
        pomo = [
            PomodoroSession(
                timestamp="2026-12-28T10:25:00-04:00",
                date="2026-12-28",
                duration_minutes=25,
                target="lei8112/art1",
                subject="lei8112",
            )
        ]
        # Atividade 1: 10:05..10:20 (100% dentro do Pomodoro -> 0s extras)
        # Atividade 2: 10:20..10:35 (5m dentro + 10m fora -> apenas 600s extras)
        # Atividade 3: 11:00..11:15 (100% fora do Pomodoro -> 900s extras)
        clock = _MockClock(datetime(2026, 12, 28, 10, 5, 0, tzinfo=self.tz))
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            tracker = ActiveStudyTracker(ws, idle_timeout_s=1000.0, flush_interval_s=3600.0, clock=clock)
            tracker.record_activity("lei8112")
            clock.advance(900)  # 10:20
            tracker.record_activity("lei8112")
            tracker.flush()

            clock.now = datetime(2026, 12, 28, 10, 20, 0, tzinfo=self.tz)
            tracker.record_activity("lei8112")
            clock.advance(900)  # 10:35
            tracker.record_activity("lei8112")
            tracker.flush()

            clock.now = datetime(2026, 12, 28, 11, 0, 0, tzinfo=self.tz)
            tracker.record_activity("redes")
            clock.advance(900)  # 11:15
            tracker.record_activity("redes")
            tracker.flush()

            segs = tracker.list_segments(include_in_memory=False)
            slices, pomo_s, active_extra_s = deduplicate_study_time(pomo, segs, tz=self.tz)
            self.assertEqual(pomo_s, 1500)        # 25 min
            self.assertEqual(active_extra_s, 1500)  # 10 min + 15 min = 25 min extras (sem duplicar!)
            self.assertEqual(sum(s.duration_seconds for s in slices), 3000)  # 50 min totais

            dash = build_study_dashboard(
                pomo,
                [],
                [],
                [],
                activity_entries=segs,
                period_days=7,
                today=date(2026, 12, 28),
                tz=self.tz,
            )
            self.assertEqual(dash.period_focus_minutes, 50)
            self.assertEqual(dash.period_pomodoro_seconds, 1500)
            self.assertEqual(dash.period_active_seconds, 1500)


if __name__ == "__main__":
    unittest.main()
