import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from bot import (
    DEFAULT_QUESTIONS,
    EAST_AFRICA,
    QUESTION_COUNT,
    QuizStore,
    active_quiz_date,
    format_quiz,
    format_learning,
    next_quiz_start,
)


class QuizScheduleTests(unittest.TestCase):
    def test_quiz_window_uses_ethiopian_time_and_excludes_close_time(self) -> None:
        self.assertEqual(active_quiz_date(datetime(2026, 12, 5, 11, 0, tzinfo=timezone.utc)), "2026-12-05")
        self.assertEqual(active_quiz_date(datetime(2026, 12, 5, 11, 19, 59, tzinfo=timezone.utc)), "2026-12-05")
        self.assertIsNone(active_quiz_date(datetime(2026, 12, 5, 11, 20, tzinfo=timezone.utc)))
        self.assertIsNone(active_quiz_date(datetime(2026, 12, 4, 11, 0, tzinfo=timezone.utc)))

    def test_next_quiz_start_advances_after_saturday_start(self) -> None:
        now = datetime(2026, 12, 5, 14, 20, tzinfo=EAST_AFRICA)
        self.assertEqual(next_quiz_start(now), datetime(2026, 12, 12, 14, 0, tzinfo=EAST_AFRICA))


class QuizStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = QuizStore(Path(self.temp_dir.name) / "quiz.sqlite3")
        self.store.initialize()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_question_bank_has_fifteen_questions_and_quiz_format_fits_telegram(self) -> None:
        questions = self.store.questions()
        self.assertEqual(len(DEFAULT_QUESTIONS), QUESTION_COUNT)
        self.assertEqual(len(questions), QUESTION_COUNT)
        self.assertLess(len(format_quiz(questions)), 4096)
        self.assertLess(len(format_learning(questions)), 4096)

    def test_quiz_keeps_a_snapshot_when_admin_edits_future_questions(self) -> None:
        original = self.store.create_quiz("2026-12-05")
        self.store.set_question(
            1,
            "Updated question?",
            ("Choice A", "Choice B", "Choice C", "Choice D"),
            "A",
            "Example 1:1",
        )
        self.assertEqual(self.store.create_quiz("2026-12-05"), original)
        self.assertEqual(self.store.create_quiz("2026-12-12")[0]["prompt"], "Updated question?")

    def test_rejects_question_bank_edits_that_exceed_telegram_message_limit(self) -> None:
        original_question = self.store.questions()[0]
        with self.assertRaisesRegex(ValueError, "message limit"):
            self.store.set_question(
                1,
                "Q" * 4096,
                ("A", "B", "C", "D"),
                "A",
                "Example 1:1",
            )
        self.assertEqual(self.store.questions()[0], original_question)

    def test_answers_can_be_changed_and_tied_winners_are_returned(self) -> None:
        quiz_date = "2026-12-05"
        self.store.create_quiz(quiz_date)
        self.store.register_participant(quiz_date, 101, "Member One")
        self.store.register_participant(quiz_date, 202, "Member Two")

        self.assertEqual(self.store.submit_answer(quiz_date, 101, 1, "A"), (1, 0))
        self.assertEqual(self.store.submit_answer(quiz_date, 101, 1, "B"), (1, 1))
        self.assertEqual(self.store.progress(quiz_date, 101), (1, 1))
        self.store.submit_answer(quiz_date, 202, 1, "B")

        result = self.store.close_quiz(quiz_date)
        self.assertIsNotNone(result)
        self.assertEqual({person.user_id for person in result.winners}, {101, 202})
        self.assertEqual(result.participants[0].score, 1)
        self.assertEqual(self.store.close_quiz(quiz_date), result)
        with self.assertRaisesRegex(ValueError, "no open quiz"):
            self.store.submit_answer(quiz_date, 101, 2, "A")

    def test_rejects_invalid_answer_choices(self) -> None:
        with self.assertRaisesRegex(ValueError, "A, B, C, or D"):
            self.store.submit_answer("2026-12-05", 101, 1, "E")


if __name__ == "__main__":
    unittest.main()
