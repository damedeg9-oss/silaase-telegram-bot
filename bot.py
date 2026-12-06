from __future__ import annotations

import json
import logging
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.request import HTTPXRequest


LOGGER = logging.getLogger(__name__)
EAST_AFRICA = ZoneInfo("Africa/Addis_Ababa")
QUIZ_START = time(hour=14, minute=0, tzinfo=EAST_AFRICA)
QUIZ_END = time(hour=14, minute=20, tzinfo=EAST_AFRICA)
QUESTION_COUNT = 15
LETTERS = ("A", "B", "C", "D")


@dataclass(frozen=True)
class Question:
    prompt: str
    options: tuple[str, str, str, str]
    answer: str
    reference: str


@dataclass(frozen=True)
class ParticipantResult:
    user_id: int
    display_name: str
    answered: int
    score: int


@dataclass(frozen=True)
class QuizResult:
    quiz_date: str
    participants: tuple[ParticipantResult, ...]
    winners: tuple[ParticipantResult, ...]


DEFAULT_QUESTIONS: tuple[Question, ...] = (
    Question("Who built the ark?", ("Moses", "Noah", "Abraham", "Joseph"), "B", "Genesis 6-7"),
    Question("Who led the Israelites out of Egypt?", ("Joshua", "Aaron", "Moses", "Samuel"), "C", "Exodus 3-14"),
    Question("Who defeated Goliath?", ("David", "Saul", "Jonathan", "Solomon"), "A", "1 Samuel 17"),
    Question(
        "Which king was known for asking God for wisdom?",
        ("Hezekiah", "Solomon", "Josiah", "Ahab"),
        "B",
        "1 Kings 3",
    ),
    Question(
        "Which prophet was swallowed by a great fish?",
        ("Elijah", "Isaiah", "Jonah", "Hosea"),
        "C",
        "Jonah 1-2",
    ),
    Question("In which town was Jesus born?", ("Nazareth", "Jerusalem", "Bethany", "Bethlehem"), "D", "Matthew 2:1"),
    Question("Who was the mother of Jesus?", ("Martha", "Mary", "Elizabeth", "Anna"), "B", "Luke 1:26-31"),
    Question("How many apostles did Jesus appoint?", ("Ten", "Eleven", "Twelve", "Fourteen"), "C", "Luke 6:13"),
    Question(
        "At the wedding in Cana, what did Jesus turn water into?",
        ("Oil", "Wine", "Milk", "Bread"),
        "B",
        "John 2:1-11",
    ),
    Question("Who baptized Jesus?", ("Peter", "John the Baptist", "Andrew", "Philip"), "B", "Matthew 3:13-17"),
    Question("Which disciple denied Jesus three times?", ("Thomas", "Judas", "Peter", "James"), "C", "Luke 22:54-62"),
    Question("Who climbed a tree to see Jesus in Jericho?", ("Nicodemus", "Zacchaeus", "Bartimaeus", "Cornelius"), "B", "Luke 19:1-10"),
    Question("Who did Jesus raise from the dead in Bethany?", ("Lazarus", "Stephen", "Jairus", "Nain's son"), "A", "John 11"),
    Question("What name is Saul also known by after his conversion?", ("Barnabas", "Silas", "Paul", "Timothy"), "C", "Acts 9:1-19; 13:9"),
    Question(
        "What happened to the disciples at Pentecost?",
        ("They crossed the Jordan", "The Holy Spirit came upon them", "They built the temple", "They sailed to Rome"),
        "B",
        "Acts 2:1-4",
    ),
)


class QuizStore:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS questions (
                    number INTEGER PRIMARY KEY CHECK (number BETWEEN 1 AND 15),
                    prompt TEXT NOT NULL,
                    options_json TEXT NOT NULL,
                    answer TEXT NOT NULL CHECK (answer IN ('A', 'B', 'C', 'D')),
                    reference TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS quizzes (
                    quiz_date TEXT PRIMARY KEY,
                    questions_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
                    result_announced INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS participants (
                    quiz_date TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    display_name TEXT NOT NULL,
                    PRIMARY KEY (quiz_date, user_id),
                    FOREIGN KEY (quiz_date) REFERENCES quizzes (quiz_date)
                );
                CREATE TABLE IF NOT EXISTS answers (
                    quiz_date TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    question_number INTEGER NOT NULL,
                    choice TEXT NOT NULL CHECK (choice IN ('A', 'B', 'C', 'D')),
                    is_correct INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
                    submitted_at TEXT NOT NULL,
                    PRIMARY KEY (quiz_date, user_id, question_number),
                    FOREIGN KEY (quiz_date, user_id)
                        REFERENCES participants (quiz_date, user_id)
                );
                """
            )
            for number, question in enumerate(DEFAULT_QUESTIONS, start=1):
                connection.execute(
                    """
                    INSERT OR IGNORE INTO questions
                        (number, prompt, options_json, answer, reference)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        number,
                        question.prompt,
                        json.dumps(question.options, ensure_ascii=False),
                        question.answer,
                        question.reference,
                    ),
                )

    @staticmethod
    def _question_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = connection.execute("SELECT * FROM questions ORDER BY number").fetchall()
        return [
            {
                "number": row["number"],
                "prompt": row["prompt"],
                "options": json.loads(row["options_json"]),
                "answer": row["answer"],
                "reference": row["reference"],
            }
            for row in rows
        ]

    def questions(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection:
            return self._question_rows(connection)

    def set_question(
        self,
        number: int,
        prompt: str,
        options: tuple[str, str, str, str],
        answer: str,
        reference: str,
    ) -> None:
        if not 1 <= number <= QUESTION_COUNT:
            raise ValueError(f"Question number must be between 1 and {QUESTION_COUNT}.")
        if not prompt or not reference or any(not option for option in options):
            raise ValueError("The question, all four choices, and the Bible reference are required.")
        if answer not in LETTERS:
            raise ValueError("The correct answer must be A, B, C, or D.")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO questions (number, prompt, options_json, answer, reference)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(number) DO UPDATE SET
                    prompt = excluded.prompt,
                    options_json = excluded.options_json,
                    answer = excluded.answer,
                    reference = excluded.reference
                """,
                (number, prompt, json.dumps(options, ensure_ascii=False), answer, reference),
            )
            questions = self._question_rows(connection)
            if len(format_quiz(questions)) > 4096 or len(format_learning(questions)) > 4096:
                raise ValueError("The full question bank would exceed Telegram's message limit.")

    def create_quiz(self, quiz_date: str) -> list[dict[str, Any]]:
        questions = self.questions()
        if len(questions) != QUESTION_COUNT:
            raise RuntimeError(f"The question bank must contain exactly {QUESTION_COUNT} questions.")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO quizzes (quiz_date, questions_json, status)
                VALUES (?, ?, 'open')
                """,
                (quiz_date, json.dumps(questions, ensure_ascii=False)),
            )
            row = connection.execute(
                "SELECT questions_json FROM quizzes WHERE quiz_date = ?", (quiz_date,)
            ).fetchone()
            if row is None:
                raise RuntimeError(f"Could not create or load quiz for {quiz_date}.")
            return json.loads(row["questions_json"])

    def register_participant(self, quiz_date: str, user_id: int, display_name: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO participants (quiz_date, user_id, display_name)
                VALUES (?, ?, ?)
                ON CONFLICT(quiz_date, user_id)
                DO UPDATE SET display_name = excluded.display_name
                """,
                (quiz_date, user_id, display_name),
            )

    def progress(self, quiz_date: str, user_id: int) -> tuple[int, int]:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS answered, COALESCE(SUM(is_correct), 0) AS score
                FROM answers WHERE quiz_date = ? AND user_id = ?
                """,
                (quiz_date, user_id),
            ).fetchone()
        return row["answered"], row["score"]

    def submit_answer(self, quiz_date: str, user_id: int, number: int, choice: str) -> tuple[int, int]:
        if not 1 <= number <= QUESTION_COUNT:
            raise ValueError(f"Question number must be between 1 and {QUESTION_COUNT}.")
        normalized_choice = choice.upper()
        if normalized_choice not in LETTERS:
            raise ValueError("Answer choice must be A, B, C, or D.")
        with closing(self._connect()) as connection, connection:
            quiz = connection.execute(
                "SELECT questions_json, status FROM quizzes WHERE quiz_date = ?", (quiz_date,)
            ).fetchone()
            if quiz is None or quiz["status"] != "open":
                raise ValueError("There is no open quiz right now.")
            participant = connection.execute(
                "SELECT 1 FROM participants WHERE quiz_date = ? AND user_id = ?",
                (quiz_date, user_id),
            ).fetchone()
            if participant is None:
                raise ValueError("Send /quiz first to join this week's competition.")
            questions = json.loads(quiz["questions_json"])
            question = questions[number - 1]
            is_correct = int(normalized_choice == question["answer"])
            connection.execute(
                """
                INSERT INTO answers
                    (quiz_date, user_id, question_number, choice, is_correct, submitted_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(quiz_date, user_id, question_number)
                DO UPDATE SET
                    choice = excluded.choice,
                    is_correct = excluded.is_correct,
                    submitted_at = excluded.submitted_at
                """,
                (quiz_date, user_id, number, normalized_choice, is_correct, datetime.now(EAST_AFRICA).isoformat()),
            )
            progress = connection.execute(
                """
                SELECT COUNT(*) AS answered, COALESCE(SUM(is_correct), 0) AS score
                FROM answers WHERE quiz_date = ? AND user_id = ?
                """,
                (quiz_date, user_id),
            ).fetchone()
            return progress["answered"], progress["score"]

    def close_quiz(self, quiz_date: str) -> QuizResult | None:
        with closing(self._connect()) as connection, connection:
            quiz = connection.execute(
                "SELECT status FROM quizzes WHERE quiz_date = ?", (quiz_date,)
            ).fetchone()
            if quiz is None:
                return None
            if quiz["status"] == "open":
                connection.execute(
                    "UPDATE quizzes SET status = 'closed' WHERE quiz_date = ?", (quiz_date,)
                )
            rows = connection.execute(
                """
                SELECT p.user_id, p.display_name,
                       COUNT(a.question_number) AS answered,
                       COALESCE(SUM(a.is_correct), 0) AS score
                FROM participants AS p
                LEFT JOIN answers AS a
                    ON a.quiz_date = p.quiz_date AND a.user_id = p.user_id
                WHERE p.quiz_date = ?
                GROUP BY p.user_id, p.display_name
                ORDER BY score DESC, p.display_name COLLATE NOCASE
                """,
                (quiz_date,),
            ).fetchall()
            participants = tuple(
                ParticipantResult(
                    user_id=row["user_id"],
                    display_name=row["display_name"],
                    answered=row["answered"],
                    score=row["score"],
                )
                for row in rows
            )
            top_score = participants[0].score if participants else None
            winners = tuple(person for person in participants if person.score == top_score)
            return QuizResult(quiz_date, participants, winners)

    def latest_quiz_result(self) -> QuizResult | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT quiz_date FROM quizzes WHERE status = 'closed' ORDER BY quiz_date DESC LIMIT 1"
            ).fetchone()
        return self.close_quiz(row["quiz_date"]) if row else None

    def unannounced_quizzes(self) -> list[str]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT quiz_date FROM quizzes
                WHERE status = 'closed' AND result_announced = 0
                ORDER BY quiz_date
                """
            ).fetchall()
        return [row["quiz_date"] for row in rows]

    def mark_result_announced(self, quiz_date: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE quizzes SET result_announced = 1 WHERE quiz_date = ?", (quiz_date,)
            )

    def set_announcement_chat(self, chat_id: int) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO settings (key, value) VALUES ('announcement_chat_id', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(chat_id),),
            )

    def announcement_chat(self) -> int | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = 'announcement_chat_id'"
            ).fetchone()
        return int(row["value"]) if row else None


def active_quiz_date(now: datetime | None = None) -> str | None:
    local_now = (now or datetime.now(EAST_AFRICA)).astimezone(EAST_AFRICA)
    if local_now.weekday() != 5:
        return None
    start = datetime.combine(local_now.date(), QUIZ_START)
    end = datetime.combine(local_now.date(), QUIZ_END)
    if start <= local_now < end:
        return local_now.date().isoformat()
    return None


def next_quiz_start(now: datetime | None = None) -> datetime:
    local_now = (now or datetime.now(EAST_AFRICA)).astimezone(EAST_AFRICA)
    days_until_saturday = (5 - local_now.weekday()) % 7
    candidate = local_now.date() + timedelta(days=days_until_saturday)
    start = datetime.combine(candidate, QUIZ_START)
    if start <= local_now:
        start += timedelta(days=7)
    return start


def format_quiz(questions: list[dict[str, Any]]) -> str:
    sections = [
        f"{question['number']}. {question['prompt']}\n"
        + "\n".join(
            f"{letter}) {option}" for letter, option in zip(LETTERS, question["options"])
        )
        for question in questions
    ]
    return (
        "Weekly Bible Quiz — 15 questions\n"
        "Reply privately with /answer <number> <A-D>. "
        "You may change an answer before the quiz closes.\n\n"
        + "\n\n".join(sections)
    )


def format_learning(questions: list[dict[str, Any]]) -> str:
    lessons = [
        f"{question['number']}. {question['prompt']}\n"
        f"Answer: {question['options'][LETTERS.index(question['answer'])]} "
        f"({question['answer']}) — {question['reference']}"
        for question in questions
    ]
    return "Bible learning questions and answers:\n\n" + "\n\n".join(lessons)


def store_for(context: ContextTypes.DEFAULT_TYPE) -> QuizStore:
    return context.application.bot_data["store"]


def admin_ids_for(context: ContextTypes.DEFAULT_TYPE) -> frozenset[int]:
    return context.application.bot_data["admin_ids"]


async def require_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    user = update.effective_user
    if message is None:
        return False
    if not admin_ids_for(context):
        await message.reply_text(
            "Admin commands are disabled. Set ADMIN_USER_IDS in .env to your Telegram user ID, then restart the bot."
        )
        return False
    if user is None or user.id not in admin_ids_for(context):
        await message.reply_text("This command is available to authorized church administrators only.")
        return False
    return True


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return
    quiz_link = bool(context.args and context.args[0] == "quiz")
    await message.reply_text(
        "Baga nagaan dhuftan! Waldaa Silaase Wirtuu Walisoo - Yaa'ii Mooraa.\n"
        "Welcome! Use /help to see quiz, Bible learning, and bot commands."
        + ("\nYou opened the weekly quiz link. Send /quiz during the competition to join." if quiz_link else "")
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is not None:
        help_text = (
            "Commands:\n"
            "/quiz — join the Saturday quiz (available 2:00–2:20 PM Ethiopia time)\n"
            "/answer <number> <A-D> — submit or change an answer privately\n"
            "/progress — see your submitted-answer count and score\n"
            "/learn — study the quiz questions with answers and Bible references\n"
            "/id — show your Telegram user ID for administrator setup\n"
            "Church announcements and feedback polls are shared in the registered group."
        )
        user = update.effective_user
        if user is not None and user.id in admin_ids_for(context):
            help_text += "\n/admin — view church administrator commands"
        await message.reply_text(help_text)


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is not None and user is not None:
        setup_note = (
            " No administrator is configured yet; add this ID to ADMIN_USER_IDS in .env and restart the bot."
            if not admin_ids_for(context)
            else ""
        )
        await message.reply_text(f"Your Telegram user ID is {user.id}.{setup_note}")


async def quiz_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type != "private":
        await message.reply_text("For privacy, open a private chat with the bot and send /quiz there.")
        return
    quiz_date = active_quiz_date()
    if quiz_date is None:
        start = next_quiz_start()
        await message.reply_text(
            f"The weekly quiz opens Saturday at 2:00 PM Ethiopia time and closes at 2:20 PM. "
            f"Next quiz: {start:%A, %d %B at %H:%M} (Africa/Addis_Ababa)."
        )
        return
    store = store_for(context)
    questions = store.create_quiz(quiz_date)
    display_name = user.full_name or user.username or str(user.id)
    store.register_participant(quiz_date, user.id, display_name)
    await message.reply_text(format_quiz(questions))


async def answer_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type != "private":
        await message.reply_text("Submit quiz answers in a private chat with the bot.")
        return
    if len(context.args) != 2 or not context.args[0].isdigit():
        await message.reply_text("Usage: /answer <question number 1-15> <A, B, C, or D>")
        return
    quiz_date = active_quiz_date()
    if quiz_date is None:
        await message.reply_text("The quiz is closed. It is open Saturdays from 2:00 to 2:20 PM Ethiopia time.")
        return
    try:
        answered, score = store_for(context).submit_answer(
            quiz_date, user.id, int(context.args[0]), context.args[1]
        )
    except ValueError as error:
        await message.reply_text(str(error))
        return
    await message.reply_text(
        f"Answer saved. Progress: {answered}/{QUESTION_COUNT} answered; current score {score}."
    )


async def progress_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type != "private":
        await message.reply_text("For privacy, check your quiz progress in a private chat with the bot.")
        return
    quiz_date = active_quiz_date()
    if quiz_date is None:
        await message.reply_text("Progress is available during the Saturday quiz (2:00–2:20 PM Ethiopia time).")
        return
    store = store_for(context)
    answered, score = store.progress(quiz_date, user.id)
    await message.reply_text(
        f"Progress: {answered}/{QUESTION_COUNT} answered; current score {score}."
    )


async def learn_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return
    if active_quiz_date() is not None:
        await message.reply_text("Bible quiz answers are available with /learn after the competition closes.")
        return
    questions = store_for(context).questions()
    await message.reply_text(format_learning(questions))


async def set_group_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    if chat.type not in ("group", "supergroup"):
        await message.reply_text("Run /setgroup inside the church group where announcements should be posted.")
        return
    store = store_for(context)
    store.set_announcement_chat(chat.id)
    for quiz_date in store.unannounced_quizzes():
        await announce_result(store, context.bot, quiz_date)
    await message.reply_text("This group is now registered for quiz notices, announcements, and feedback polls.")


async def announcement_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    if message is None:
        return
    raw_text = message.text or ""
    announcement = raw_text.partition(" ")[2].strip()
    if not announcement:
        await message.reply_text("Usage: /announce <announcement text>")
        return
    if len(announcement) > 4096:
        await message.reply_text("Announcements must be 4096 characters or fewer.")
        return
    chat_id = store_for(context).announcement_chat()
    if chat_id is None:
        await message.reply_text("No announcement group is registered. Run /setgroup in the church group first.")
        return
    await context.bot.send_message(chat_id=chat_id, text=announcement)
    await message.reply_text("Announcement sent.")


async def poll_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    if message is None:
        return
    raw_text = message.text or ""
    poll_data = raw_text.partition(" ")[2]
    parts = [part.strip() for part in poll_data.split("|")]
    if len(parts) < 3 or any(not part for part in parts):
        await message.reply_text(
            "Usage: /poll <question> | <option 1> | <option 2> [| <more options>]"
        )
        return
    if not 2 <= len(parts[1:]) <= 12:
        await message.reply_text("A Telegram poll needs between 2 and 12 answer options.")
        return
    if len(parts[0]) > 300 or any(len(option) > 100 for option in parts[1:]):
        await message.reply_text("Poll questions may be at most 300 characters and each option at most 100.")
        return
    chat_id = store_for(context).announcement_chat()
    if chat_id is None:
        await message.reply_text("No announcement group is registered. Run /setgroup in the church group first.")
        return
    await context.bot.send_poll(
        chat_id=chat_id,
        question=parts[0],
        options=parts[1:],
        is_anonymous=False,
        allows_multiple_answers=False,
    )
    await message.reply_text("Feedback poll sent.")


async def questions_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    if message is None:
        return
    questions = store_for(context).questions()
    await message.reply_text(
        "Question bank:\n"
        + "\n".join(f"{question['number']}. {question['prompt']}" for question in questions)
        + "\n\nEdit with /setquestion <number> | <question> | <A text> | <B text> "
        "| <C text> | <D text> | <correct letter> | <Bible reference>"
    )


async def set_question_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    if message is None:
        return
    raw_text = message.text or ""
    parts = [part.strip() for part in raw_text.partition(" ")[2].split("|")]
    if len(parts) != 8:
        await message.reply_text(
            "Usage: /setquestion <number> | <question> | <A text> | <B text> "
            "| <C text> | <D text> | <correct letter> | <Bible reference>"
        )
        return
    try:
        number = int(parts[0])
        options = (parts[2], parts[3], parts[4], parts[5])
        store_for(context).set_question(number, parts[1], options, parts[6].upper(), parts[7])
    except ValueError as error:
        await message.reply_text(str(error))
        return
    await message.reply_text(f"Question {number} saved for future weekly quizzes.")


async def results_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    if message is None:
        return
    result = store_for(context).latest_quiz_result()
    if result is None:
        await message.reply_text("There are no completed quiz results yet.")
        return
    lines = [
        f"{place}. {person.display_name} — {person.score}/{QUESTION_COUNT} "
        f"({person.answered} answers)"
        for place, person in enumerate(result.participants[:20], start=1)
    ]
    if len(result.participants) > 20:
        lines.append(f"...and {len(result.participants) - 20} more participants.")
    await message.reply_text(
        f"Results for {result.quiz_date} — {len(result.participants)} participants:\n"
        + ("\n".join(lines) if lines else "No participants.")
    )


async def admin_help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update, context):
        return
    message = update.effective_message
    if message is not None:
        await message.reply_text(
            "Church administrator commands:\n"
            "/setgroup — register this group for scheduled quiz notices and broadcasts\n"
            "/announce <text> — send a church announcement\n"
            "/poll <question> | <option 1> | <option 2> [| ...] — create a feedback poll\n"
            "/questions — list the Bible quiz question bank\n"
            "/setquestion <number> | <question> | <A> | <B> | <C> | <D> | <key> | <reference>\n"
            "/results — view the latest competition results"
        )


async def announce_result(store: QuizStore, bot: Any, quiz_date: str) -> None:
    result = store.close_quiz(quiz_date)
    if result is None:
        return
    chat_id = store.announcement_chat()
    if chat_id is None:
        LOGGER.error("Cannot announce quiz results for %s: no group is registered.", quiz_date)
        return
    if not result.participants:
        text = f"The Bible quiz for {quiz_date} is closed. There were no submissions this week."
    else:
        shown_winners = result.winners[:20]
        winner_lines = "\n".join(
            f"{winner.display_name} — {winner.score}/{QUESTION_COUNT}" for winner in shown_winners
        )
        more_winners = len(result.winners) - len(shown_winners)
        if more_winners:
            winner_lines += f"\n...and {more_winners} more tied winner(s)."
        text = (
            f"Bible quiz results for {quiz_date}:\n"
            f"Winner(s):\n{winner_lines}\n"
            f"Participants: {len(result.participants)}. Congratulations!"
        )
    await bot.send_message(chat_id=chat_id, text=text)
    store.mark_result_announced(quiz_date)


async def weekly_quiz_start(context: ContextTypes.DEFAULT_TYPE) -> None:
    store = store_for(context)
    quiz_date = datetime.now(EAST_AFRICA).date().isoformat()
    store.create_quiz(quiz_date)
    chat_id = store.announcement_chat()
    if chat_id is None:
        LOGGER.error("Weekly quiz is open for %s, but no announcement group is registered.", quiz_date)
        return
    username = context.bot.username
    if not username:
        raise RuntimeError("Telegram did not provide the bot username needed for the quiz link.")
    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "The weekly Bible quiz is now open! It closes at 2:20 PM Ethiopia time.\n"
            "Open the bot in a private chat, send /quiz, then submit answers with "
            "/answer <number> <A-D>.\n"
            f"https://t.me/{username}?start=quiz"
        ),
    )


async def weekly_quiz_close(context: ContextTypes.DEFAULT_TYPE) -> None:
    quiz_date = datetime.now(EAST_AFRICA).date().isoformat()
    await announce_result(store_for(context), context.bot, quiz_date)


async def post_init(application: Application) -> None:
    job_queue = application.job_queue
    if job_queue is None:
        raise RuntimeError(
            "The Telegram JobQueue is unavailable. Install dependencies from requirements.txt "
            "to enable weekly scheduling."
        )
    job_queue.run_daily(
        weekly_quiz_start,
        time=QUIZ_START,
        days=(6,),
        name="weekly-quiz-start",
    )
    job_queue.run_daily(
        weekly_quiz_close,
        time=QUIZ_END,
        days=(6,),
        name="weekly-quiz-close",
    )
    store: QuizStore = application.bot_data["store"]
    for quiz_date in store.unannounced_quizzes():
        await announce_result(store, application.bot, quiz_date)


def parse_admin_ids(raw_value: str) -> frozenset[int]:
    values = [value.strip() for value in raw_value.split(",") if value.strip()]
    if any(not value.isdecimal() for value in values):
        raise ValueError("ADMIN_USER_IDS must be a comma-separated list of numeric Telegram user IDs.")
    return frozenset(int(value) for value in values)


def main() -> None:
    load_dotenv()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN is missing. Add your Telegram bot token to the local .env file.")
    admin_ids = parse_admin_ids(os.getenv("ADMIN_USER_IDS", ""))
    if not admin_ids:
        LOGGER.warning(
            "ADMIN_USER_IDS is not configured. The bot can start, but church administrator commands are disabled."
        )
    store = QuizStore(Path(__file__).with_name("bot_data.sqlite3"))
    store.initialize()
    request = HTTPXRequest(
        connect_timeout=60,
        read_timeout=60,
        write_timeout=60,
        pool_timeout=60,
    )
    application = Application.builder().token(token).request(request).post_init(post_init).build()
    application.bot_data["store"] = store
    application.bot_data["admin_ids"] = admin_ids
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("id", id_command))
    application.add_handler(CommandHandler("quiz", quiz_command))
    application.add_handler(CommandHandler("answer", answer_command))
    application.add_handler(CommandHandler("progress", progress_command))
    application.add_handler(CommandHandler("learn", learn_command))
    application.add_handler(CommandHandler("setgroup", set_group_command))
    application.add_handler(CommandHandler("announce", announcement_command))
    application.add_handler(CommandHandler("poll", poll_command))
    application.add_handler(CommandHandler("questions", questions_command))
    application.add_handler(CommandHandler("setquestion", set_question_command))
    application.add_handler(CommandHandler("results", results_command))
    application.add_handler(CommandHandler("admin", admin_help_command))
    LOGGER.info("Silaase Telegram bot is starting.")
    application.run_polling()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
