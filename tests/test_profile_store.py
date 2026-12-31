"""Testes unitários do ProfileStore, scratchpad diário e helpers da tela Today."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from mdnotes.profile_store import (
    DEFAULT_POMODORO_GOAL,
    MAX_POMODORO_GOAL,
    MIN_POMODORO_GOAL,
    ProfileStore,
    clamp_pomodoro_goal,
    compute_milestone_countdown,
    estimate_review_minutes,
    greeting_period_for_hour,
    parse_daily_note_tasks,
    toggle_daily_note_task_in_markdown,
)


class ProfileStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.profile_path = self.root / "profile.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_file_returns_safe_defaults(self) -> None:
        store = ProfileStore(self.profile_path)
        p = store.profile
        self.assertEqual(p.display_name, "")
        self.assertEqual(p.milestone_title, "")
        self.assertEqual(p.milestone_detail, "")
        self.assertEqual(p.milestone_date, "")
        self.assertEqual(p.daily_pomodoro_goal, DEFAULT_POMODORO_GOAL)
        self.assertFalse(p.onboarding_completed)
        self.assertFalse(p.start_on_today)
        self.assertEqual(store.get_scratchpad(date(2026, 12, 30)), "")

    def test_save_and_reload_persists_profile_and_daily_scratchpad(self) -> None:
        notified: list[bool] = []
        store = ProfileStore(self.profile_path)
        store.subscribe(lambda: notified.append(True))

        store.update_profile(
            display_name="  Ana  ",
            milestone_title="Concurso",
            milestone_detail="Direito Constitucional",
            milestone_date="2027-01-17",
            daily_pomodoro_goal=6,
            onboarding_completed=True,
            start_on_today=True,
        )
        self.assertTrue(self.profile_path.is_file())
        self.assertEqual(len(notified), 1)

        changed = store.set_scratchpad("- Revisar art. 5º\n- Fazer questões", date(2026, 12, 30))
        self.assertTrue(changed)
        self.assertFalse(
            store.set_scratchpad("- Revisar art. 5º\n- Fazer questões", date(2026, 12, 30))
        )

        reloaded = ProfileStore(self.profile_path)
        p = reloaded.profile
        self.assertEqual(p.display_name, "Ana")
        self.assertEqual(p.milestone_title, "Concurso")
        self.assertEqual(p.milestone_detail, "Direito Constitucional")
        self.assertEqual(p.milestone_date, "2027-01-17")
        self.assertEqual(p.daily_pomodoro_goal, 6)
        self.assertTrue(p.onboarding_completed)
        self.assertTrue(p.start_on_today)
        # Scratchpad é por dia: outro dia começa vazio limpo
        self.assertEqual(
            reloaded.get_scratchpad(date(2026, 12, 30)),
            "- Revisar art. 5º\n- Fazer questões",
        )
        self.assertEqual(reloaded.get_scratchpad(date(2026, 12, 31)), "")

    def test_corrupted_or_partial_json_falls_back_cleanly(self) -> None:
        self.profile_path.write_text("{not valid json", encoding="utf-8")
        store = ProfileStore(self.profile_path)
        self.assertEqual(store.profile.daily_pomodoro_goal, DEFAULT_POMODORO_GOAL)
        self.assertEqual(store.profile.display_name, "")

        self.profile_path.write_text("[]", encoding="utf-8")
        store.reload(notify=False)
        self.assertEqual(store.profile.display_name, "")

        self.profile_path.write_text(
            json.dumps(
                {
                    "display_name": "  Maria  ",
                    "milestone_date": "invalid-date",
                    "daily_pomodoro_goal": 999,
                    "scratchpad_by_date": {"bad": "x", "2026-12-30": "ok", "2026-12-31": 123},
                }
            ),
            encoding="utf-8",
        )
        store.reload(notify=False)
        self.assertEqual(store.profile.display_name, "Maria")
        self.assertEqual(store.profile.milestone_date, "")
        self.assertEqual(store.profile.daily_pomodoro_goal, MAX_POMODORO_GOAL)
        self.assertEqual(store.get_scratchpad("2026-12-30"), "ok")
        self.assertEqual(store.get_scratchpad("2026-12-31"), "")

    def test_clamp_pomodoro_goal_bounds(self) -> None:
        self.assertEqual(clamp_pomodoro_goal(0), MIN_POMODORO_GOAL)
        self.assertEqual(clamp_pomodoro_goal(-5), MIN_POMODORO_GOAL)
        self.assertEqual(clamp_pomodoro_goal(99), MAX_POMODORO_GOAL)
        self.assertEqual(clamp_pomodoro_goal("bad"), DEFAULT_POMODORO_GOAL)
        self.assertEqual(clamp_pomodoro_goal(5), 5)

    def test_greeting_period_by_local_hour(self) -> None:
        self.assertEqual(greeting_period_for_hour(5), "morning")
        self.assertEqual(greeting_period_for_hour(11), "morning")
        self.assertEqual(greeting_period_for_hour(12), "afternoon")
        self.assertEqual(greeting_period_for_hour(17), "afternoon")
        self.assertEqual(greeting_period_for_hour(18), "evening")
        self.assertEqual(greeting_period_for_hour(23), "evening")
        self.assertEqual(greeting_period_for_hour(2), "evening")

    def test_milestone_countdown_cases(self) -> None:
        today = date(2026, 12, 30)
        self.assertIsNone(compute_milestone_countdown("", today=today))
        self.assertIsNone(compute_milestone_countdown("2026-99-99", today=today))
        self.assertEqual(compute_milestone_countdown("2027-01-17", today=today), 18)
        self.assertEqual(compute_milestone_countdown("2026-12-31", today=today), 1)
        self.assertEqual(compute_milestone_countdown("2026-12-30", today=today), 0)
        self.assertEqual(compute_milestone_countdown("2026-12-28", today=today), -2)

    def test_estimate_review_minutes(self) -> None:
        self.assertEqual(estimate_review_minutes(0), 0)
        self.assertEqual(estimate_review_minutes(1), 2)
        self.assertEqual(estimate_review_minutes(8), 12)

    def test_parse_and_toggle_daily_note_tasks_preserves_markdown(self) -> None:
        md = (
            "# 2026-12-30\n"
            "\n"
            "## Goals\n"
            "- [ ] \n"
            "- [ ] Read chapter 4\n"
            "- [x] Review flashcards\n"
            "  * [ ] Indented subtask\n"
            "\n"
            "## Notes\n"
            "Keep this paragraph untouched.\n"
        )
        tasks = parse_daily_note_tasks(md)
        self.assertEqual(len(tasks), 3)
        self.assertEqual(tasks[0].text, "Read chapter 4")
        self.assertFalse(tasks[0].done)
        self.assertEqual(tasks[1].text, "Review flashcards")
        self.assertTrue(tasks[1].done)
        self.assertEqual(tasks[2].text, "Indented subtask")
        self.assertFalse(tasks[2].done)

        toggled = toggle_daily_note_task_in_markdown(md, tasks[0].line_index)
        self.assertIn("- [x] Read chapter 4\n", toggled)
        self.assertIn("- [x] Review flashcards\n", toggled)
        self.assertIn("Keep this paragraph untouched.\n", toggled)

        toggled_back = toggle_daily_note_task_in_markdown(toggled, tasks[1].line_index)
        self.assertIn("- [ ] Review flashcards\n", toggled_back)


if __name__ == "__main__":
    unittest.main()
