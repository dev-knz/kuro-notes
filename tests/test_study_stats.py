"""Testes unitários do motor de estatísticas de estudo (`mdnotes.study_stats`)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from mdnotes.flashcards.scheduler import (
    STATE_LEARNING,
    STATE_NEW,
    STATE_RELEARNING,
    STATE_REVIEW,
    Rating,
)
from mdnotes.flashcards.store import FlashcardStore
from mdnotes.pomodoro_log import LOG_FILENAME, METADATA_DIR_NAME, PomodoroLogStore, PomodoroSession
from mdnotes.study_stats import (
    build_deck_mastery,
    build_due_forecast,
    build_heatmap_series,
    build_study_dashboard,
    build_subject_breakdown,
)


class StudyStatsEngineTests(unittest.TestCase):
    def test_empty_inputs_return_clean_zero_and_none_metrics(self) -> None:
        today = date(2026, 12, 28)
        hm = build_heatmap_series(today, 30, [], [])
        self.assertEqual(len(hm.days), 30)
        self.assertEqual(hm.current_streak, 0)
        self.assertEqual(hm.longest_streak, 0)
        self.assertEqual(hm.active_days, 0)
        self.assertEqual(hm.total_focus_minutes, 0)
        self.assertEqual(hm.total_reviews, 0)
        self.assertTrue(all(d.level_combined == 0 for d in hm.days))

        self.assertEqual(build_subject_breakdown([], period_days=30, end_date=today), [])
        self.assertEqual(build_deck_mastery([], [], period_days=30, today=today), [])

        forecast = build_due_forecast([], today, horizon_days=7)
        self.assertEqual(len(forecast), 7)
        self.assertTrue(all(f.total_count == 0 and f.overdue_count == 0 for f in forecast))

        dash = build_study_dashboard([], [], [], [], today=today)
        self.assertIsNone(dash.period_accuracy)
        self.assertEqual(dash.due_today_total, 0)
        self.assertEqual(dash.overdue_total, 0)

    def test_legacy_pomodoro_entries_without_subject_and_top_folder_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            log_path = ws / METADATA_DIR_NAME / LOG_FILENAME
            log_path.parent.mkdir(parents=True, exist_ok=True)
            # Entradas legadas (sem campo "subject")
            legacy_lines = [
                json.dumps(
                    {
                        "timestamp": "2026-12-26T10:00:00-04:00",
                        "date": "2026-12-26",
                        "duration_minutes": 25,
                        "target": "Matemática/Cálculo/derivadas",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "timestamp": "2026-12-27T11:00:00-04:00",
                        "date": "2026-12-27",
                        "duration_minutes": 50,
                        "target": "Geral",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "timestamp": "2026-12-27T14:00:00-04:00",
                        "date": "2026-12-27",
                        "duration_minutes": 25,
                        "target": "",
                    },
                    ensure_ascii=False,
                ),
            ]
            log_path.write_text("\n".join(legacy_lines) + "\n", encoding="utf-8")

            store = PomodoroLogStore(ws)
            # Nova gravação com subject explícito coexiste com legadas
            tz = timezone(timedelta(hours=-4))
            store.record_focus_session(
                duration_minutes=30,
                target="Matemática/Álgebra/matrizes",
                subject="Matemática",
                now=datetime(2026, 12, 28, 9, 0, tzinfo=tz),
            )
            sessions = store.list_sessions()
            self.assertEqual(len(sessions), 4)

            subjects = build_subject_breakdown(
                sessions, period_days=7, end_date=date(2026, 12, 28), tz=tz
            )
            self.assertEqual(len(subjects), 2)
            # Geral tem 50 + 25 = 75 min; Matemática tem 25 + 30 = 55 min
            self.assertTrue(subjects[0].is_general)
            self.assertEqual(subjects[0].focus_minutes, 75)
            self.assertEqual(subjects[0].focus_seconds, 75 * 60)
            self.assertEqual(subjects[0].session_count, 2)

            self.assertFalse(subjects[1].is_general)
            self.assertEqual(subjects[1].subject, "Matemática")
            self.assertEqual(subjects[1].focus_minutes, 55)
            self.assertEqual(subjects[1].session_count, 2)
            self.assertAlmostEqual(subjects[0].percent + subjects[1].percent, 100.0, places=1)

    def test_late_night_sessions_and_reviews_group_by_local_date(self) -> None:
        # Fuso local UTC-4: 2026-12-28T02:30:00+00:00 == 2026-12-27 22:30 local!
        tz_minus_4 = timezone(timedelta(hours=-4))
        late_pomo = PomodoroSession(
            timestamp="2026-12-27T23:15:00-04:00",
            date="2026-12-27",
            duration_minutes=25,
            target="Física/cinematica",
        )
        late_review_utc = {
            "deck_id": 1,
            "rating": "good",
            "reviewed_at": datetime(2026, 12, 28, 2, 30, tzinfo=timezone.utc),
        }

        hm = build_heatmap_series(
            date(2026, 12, 28),
            5,
            [late_pomo],
            [late_review_utc],
            tz=tz_minus_4,
        )
        by_day = {d.day: d for d in hm.days}
        self.assertEqual(by_day[date(2026, 12, 27)].focus_minutes, 25)
        self.assertEqual(by_day[date(2026, 12, 27)].review_count, 1)
        self.assertEqual(by_day[date(2026, 12, 28)].focus_minutes, 0)
        self.assertEqual(by_day[date(2026, 12, 28)].review_count, 0)

    def test_streak_allows_today_empty_if_yesterday_active_and_tracks_longest(self) -> None:
        tz = timezone(timedelta(hours=-4))
        # Sequência antiga de 4 dias (10..13) + sequência recente de 2 dias terminando ontem (26..27)
        active_dates = [
            date(2026, 12, 10),
            date(2026, 12, 11),
            date(2026, 12, 12),
            date(2026, 12, 13),
            date(2026, 12, 26),
            date(2026, 12, 27),
        ]
        entries = [
            PomodoroSession(
                timestamp=f"{d.isoformat()}T15:00:00-04:00",
                date=d.isoformat(),
                duration_minutes=25,
                target="Direito/constitucional",
            )
            for d in active_dates
        ]
        hm = build_heatmap_series(date(2026, 12, 28), 21, entries, [], tz=tz)
        self.assertEqual(hm.current_streak, 2)
        self.assertEqual(hm.longest_streak, 4)
        self.assertEqual(hm.active_days, 6)

        # Se passar mais 1 dia sem estudar (end_date = 29), current_streak zera
        hm_broken = build_heatmap_series(date(2026, 12, 29), 21, entries, [], tz=tz)
        self.assertEqual(hm_broken.current_streak, 0)
        self.assertEqual(hm_broken.longest_streak, 4)

    def test_deck_mastery_stages_accuracy_none_safety_and_due_forecast(self) -> None:
        tz = timezone(timedelta(hours=-4))
        today = date(2026, 12, 28)

        decks = [
            {"id": 1, "name": "Cálculo"},
            {"id": 2, "name": "História"},
        ]
        cards = [
            # Deck 1: 1 novo, 1 learning vencendo hoje, 1 review atrasado (ontem), 1 mastered futuro (+3d)
            {"id": 10, "deck_id": 1, "state": STATE_NEW, "interval": 0.0, "due_at": datetime(2026, 12, 28, 12, 0, tzinfo=tz)},
            {"id": 11, "deck_id": 1, "state": STATE_LEARNING, "interval": 0.01, "due_at": datetime(2026, 12, 28, 18, 0, tzinfo=tz)},
            {"id": 12, "deck_id": 1, "state": STATE_REVIEW, "interval": 3.0, "due_at": datetime(2026, 12, 27, 15, 0, tzinfo=tz)},
            {"id": 13, "deck_id": 1, "state": STATE_REVIEW, "interval": 14.0, "due_at": datetime(2026, 12, 31, 12, 0, tzinfo=tz)},
            # Deck 2: 1 relearning atrasado, 1 review +1d — sem nenhuma revisão no log
            {"id": 20, "deck_id": 2, "state": STATE_RELEARNING, "interval": 0.01, "due_at": datetime(2026, 12, 26, 12, 0, tzinfo=tz)},
            {"id": 21, "deck_id": 2, "state": STATE_REVIEW, "interval": 2.0, "due_at": datetime(2026, 12, 29, 12, 0, tzinfo=tz)},
        ]
        reviews = [
            {"deck_id": 1, "rating": "good", "reviewed_at": datetime(2026, 12, 28, 10, 0, tzinfo=tz)},
            {"deck_id": 1, "rating": "easy", "reviewed_at": datetime(2026, 12, 27, 10, 0, tzinfo=tz)},
            {"deck_id": 1, "rating": "again", "reviewed_at": datetime(2026, 12, 27, 11, 0, tzinfo=tz)},
            {"deck_id": 1, "rating": "hard", "reviewed_at": datetime(2026, 12, 26, 10, 0, tzinfo=tz)},
        ]

        mastery = build_deck_mastery(decks, reviews, period_days=7, cards=cards, today=today, tz=tz)
        by_id = {m.deck_id: m for m in mastery}

        m1 = by_id[1]
        self.assertEqual(m1.total_cards, 4)
        self.assertEqual(m1.new_count, 1)
        self.assertEqual(m1.learning_count, 1)
        self.assertEqual(m1.review_count, 1)
        self.assertEqual(m1.mastered_count, 1)
        self.assertEqual(m1.due_today, 3)  # novo + learning hoje + atrasado
        self.assertEqual(m1.overdue_count, 1)
        self.assertEqual(m1.total_reviews, 4)
        self.assertEqual(m1.positive_reviews, 2)
        self.assertAlmostEqual(m1.accuracy or 0.0, 50.0, places=1)

        m2 = by_id[2]
        self.assertIsNone(m2.accuracy)
        self.assertEqual(m2.total_reviews, 0)
        self.assertEqual(m2.due_today, 1)
        self.assertEqual(m2.overdue_count, 1)

        forecast = build_due_forecast(decks, today, horizon_days=7, cards=cards, tz=tz)
        self.assertEqual(len(forecast), 7)
        # Dia 0 (Hoje): 2 atrasados (id 12 e id 20) + 2 para hoje (id 10 novo e id 11 learning)
        self.assertEqual(forecast[0].overdue_count, 2)
        self.assertEqual(forecast[0].due_count, 2)
        self.assertEqual(forecast[0].total_count, 4)
        # Dia +1 (29/12): 1 card (História)
        self.assertEqual(forecast[1].due_count, 1)
        self.assertEqual(forecast[1].overdue_count, 0)
        self.assertEqual(forecast[1].by_deck, (("História", 1),))
        # Dia +3 (31/12): 1 card (Cálculo)
        self.assertEqual(forecast[3].due_count, 1)
        self.assertEqual(forecast[3].by_deck, (("Cálculo", 1),))

    def test_end_to_end_with_real_flashcard_store_and_pomodoro_store(self) -> None:
        tz = timezone(timedelta(hours=-4))
        now = datetime(2026, 12, 28, 14, 0, tzinfo=tz)
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            pomo = PomodoroLogStore(ws)
            fc = FlashcardStore(ws)
            try:
                pomo.record_focus_session(
                    duration_minutes=45,
                    target="Biologia/genetica",
                    now=now,
                )
                deck = fc.create_deck("Biologia")
                c1 = fc.create_card(deck.id, "DNA?", "Ácido desoxirribonucleico", now=now)
                fc.create_card(deck.id, "RNA?", "Ácido ribonucleico", now=now)
                fc.review_card(c1.id, Rating.EASY, now=now)

                dash = build_study_dashboard(
                    pomo.list_sessions(),
                    fc.list_decks(now=now),
                    fc.list_cards(),
                    fc.list_review_logs(),
                    period_days=7,
                    today=now.date(),
                    tz=tz,
                )
                self.assertEqual(dash.period_focus_minutes, 45)
                self.assertEqual(dash.period_reviews, 1)
                self.assertAlmostEqual(dash.period_accuracy or 0.0, 100.0, places=1)
                self.assertEqual(dash.heatmap.current_streak, 1)
                self.assertEqual(dash.subjects[0].subject, "Biologia")
                # c1 graduou para +4 dias (Easy), c2 continua novo (Hoje)
                self.assertEqual(dash.forecast[0].due_count, 1)
                self.assertEqual(dash.forecast[4].due_count, 1)
            finally:
                fc.close()


if __name__ == "__main__":
    unittest.main()
