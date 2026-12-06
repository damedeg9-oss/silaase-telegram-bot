# Waldaa Silaase Wirtuu Walisoo Telegram Bot

The bot welcomes members, runs a weekly Bible quiz, shares Bible learning questions and references, sends church announcements, and collects feedback using Telegram polls.

## Setup

Requires Python 3.10 or newer. Keep the bot running for scheduled quiz notices and results.

1. Install dependencies:

   ```powershell
   py -m pip install -r requirements.txt
   ```

2. Keep your existing local `.env` file and add an `ADMIN_USER_IDS` entry. Do not copy the example token over a real token:

   ```dotenv
   ADMIN_USER_IDS=123456789
   ```

   To find your numeric Telegram user ID, start the bot, open its private chat, and send `/id`. Add the returned ID to `.env`, then restart the bot. Multiple administrators can be separated with commas.

3. Start the bot:

   ```powershell
   py bot.py
   ```

The bot token is read from `BOT_TOKEN` in `.env`. The bot can start without administrator IDs, but administrator commands stay disabled until at least one valid ID is configured.

## Configure the church group

Add the bot to the church Telegram group and allow it to send messages and polls. As a configured administrator, send `/setgroup` in that group. The chosen group receives the weekly quiz notice, winner announcement, church announcements, and feedback polls.

Participants must open a private chat with the bot and send `/start` before the quiz. At 2:00 PM every Saturday in the `Africa/Addis_Ababa` timezone, the group receives a notice. The quiz accepts answers until 2:20 PM. Participants use `/quiz` and submit answers privately with `/answer <number> <A-D>`. They can change an answer before the quiz closes. To keep the competition fair, `/learn` with answer keys is unavailable while the quiz is open. All participants tied for the highest score are announced as winners.

Quiz questions, participant answers, group settings, and results are stored in the local `bot_data.sqlite3` database. Back up this file if you need to preserve results. It is not uploaded to GitHub.

## Commands

### Member commands

- `/start` — welcome and introduction
- `/help` — command overview
- `/quiz` — join the active Saturday quiz in private chat
- `/answer <number> <A-D>` — submit or change an answer
- `/progress` — check current quiz progress
- `/learn` — study questions with answers and Bible references
- `/id` — display your Telegram user ID

### Administrator commands

- `/admin` — administrator command overview
- `/setgroup` — register the current group
- `/announce <text>` — send a church announcement
- `/poll <question> | <option 1> | <option 2> [| <more options>]` — create a non-anonymous feedback poll
- `/questions` — list the quiz question bank
- `/setquestion <number> | <question> | <A text> | <B text> | <C text> | <D text> | <correct letter> | <Bible reference>` — edit a question for future quizzes
- `/results` — view the latest completed quiz results

Question edits do not change a quiz that has already started. This version uses Telegram administrator commands; it does not include a separate web dashboard.
