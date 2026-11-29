import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BOT_NAME = "xwin"
BOT_ABOUT = "Set a daily goal, mark it complete, and track your streak inside Telegram."
BOT_DESCRIPTION = (
    "Build a daily habit with xwin. Set or edit one daily goal, mark it complete "
    "when you finish, and view your current streak and the last seven days of progress."
)
BUTTONS = ("Set a Goal", "Mark Complete", "View Progress")
MENU = {
    "keyboard": [[{"text": button}] for button in BUTTONS],
    "resize_keyboard": True,
    "is_persistent": True,
}
COMMANDS = [
    {"command": "start", "description": "Open the goal tracker"},
    {"command": "goal", "description": "Set or edit your daily goal"},
    {"command": "done", "description": "Mark today's goal complete"},
    {"command": "progress", "description": "See your streak and seven-day history"},
]


class TelegramError(Exception):
    def __init__(self, method, status=None, retry_after=None):
        super().__init__(f"{method} failed (status: {status or 'network error'})")
        self.status = status
        self.retry_after = retry_after

    @property
    def retryable(self):
        return self.status is None or self.status == 429 or self.status >= 500


class Telegram:
    def __init__(self, token):
        self.base_url = f"https://api.telegram.org/bot{token}/"

    def call(self, method, **payload):
        request = Request(
            self.base_url + method,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=45) as response:
                data = json.load(response)
        except HTTPError as error:
            status = error.code
            with error:
                if status == 429:
                    try:
                        retry_after = json.load(error).get("parameters", {}).get("retry_after")
                    except (ValueError, OSError):
                        retry_after = None
                    raise TelegramError(method, status, retry_after) from None
            raise TelegramError(method, status) from None
        except (URLError, OSError, ValueError):
            raise TelegramError(method) from None
        if not data.get("ok"):
            raise TelegramError(
                method, data.get("error_code"), data.get("parameters", {}).get("retry_after")
            )
        return data["result"]

    def configure_profile(self):
        self.call("setMyName", name=BOT_NAME)
        self.call("setMyShortDescription", short_description=BOT_ABOUT)
        self.call("setMyDescription", description=BOT_DESCRIPTION)
        self.call("setMyCommands", commands=COMMANDS)

    def reply(self, chat_id, text):
        while True:
            try:
                self.call("sendMessage", chat_id=chat_id, text=text, reply_markup=MENU)
                return
            except TelegramError as error:
                if error.status == 403:
                    return
                if not error.retryable:
                    raise
                logging.warning("%s. Retrying reply.", error)
                time.sleep(retry_delay(error))


class GoalTracker:
    def __init__(self, db):
        self.db = db
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                goal TEXT,
                editing INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS completions (
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                PRIMARY KEY (user_id, day)
            );
        """)

    def respond(self, user_id, text, today):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
            goal, editing = self.db.execute(
                "SELECT goal, editing FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()

            command = text.split(maxsplit=1)[0].split("@", 1)[0] if text.startswith("/") else ""
            if command == "/start":
                self.end_edit(user_id)
                return (
                    "Welcome to xwin. Tap Set a Goal to get started, then tap Mark Complete "
                    "when you finish. View Progress shows your streak and the last seven days. "
                    "Daily check-ins follow UTC."
                )

            if command == "/goal" or text == BUTTONS[0]:
                self.db.execute("UPDATE users SET editing = 1 WHERE user_id = ?", (user_id,))
                prompt = "Send your daily goal in one message (1 to 120 characters)."
                if goal:
                    return f"Current goal: {goal}\n\n{prompt} Changing it keeps your check-in history."
                return f"{prompt} For example: Read 10 pages."

            if command == "/done" or text == BUTTONS[1]:
                self.end_edit(user_id)
                if not goal:
                    return "Tap Set a Goal before checking in."
                result = self.db.execute(
                    "INSERT OR IGNORE INTO completions (user_id, day) VALUES (?, ?)",
                    (user_id, today.isoformat()),
                )
                if result.rowcount:
                    return f"Checked in for today: {goal}"
                return "You already checked in today. Come back tomorrow."

            if command == "/progress" or text == BUTTONS[2]:
                self.end_edit(user_id)
                if not goal:
                    return "Tap Set a Goal to start tracking your progress."
                return self.progress(user_id, goal, today)

            if editing and not command:
                clean_goal = " ".join(text.split())
                if not 1 <= len(clean_goal) <= 120:
                    return "Send a goal between 1 and 120 characters."
                self.db.execute(
                    "UPDATE users SET goal = ?, editing = 0 WHERE user_id = ?",
                    (clean_goal, user_id),
                )
                return f"Goal saved: {clean_goal}\n\nTap Mark Complete when you finish today."

            return "Choose Set a Goal, Mark Complete, or View Progress from the menu."

    def end_edit(self, user_id):
        self.db.execute("UPDATE users SET editing = 0 WHERE user_id = ?", (user_id,))

    def progress(self, user_id, goal, today):
        completed = set()
        streak = 0
        cursor = self.db.execute(
            "SELECT day FROM completions WHERE user_id = ? AND day <= ? ORDER BY day DESC",
            (user_id, today.isoformat()),
        )
        days = [today - timedelta(days=offset) for offset in range(7)]
        window = {day.isoformat() for day in days}
        expected = today
        streak_open = True
        for (day,) in cursor:
            if day in window:
                completed.add(day)
            if expected == today and day != today.isoformat():
                expected -= timedelta(days=1)
            if streak_open and day == expected.isoformat():
                streak += 1
                expected -= timedelta(days=1)
            else:
                streak_open = False
            if not streak_open and day < days[-1].isoformat():
                break

        labels = []
        for day in days:
            if day.isoformat() in completed:
                status = "Complete"
            else:
                status = "Open" if day == today else "No check-in"
            labels.append(f"{day:%a, %d %b}: {status}")
        unit = "day" if streak == 1 else "days"
        return "\n".join([
            f"Current goal: {goal}",
            f"Current streak: {streak} {unit}",
            f"Last 7 days (UTC): {len(completed)}/7 complete",
            "",
            *labels,
        ])


def handle_update(bot, tracker, update):
    message = update.get("message", {})
    chat = message.get("chat", {})
    if chat.get("type") != "private" or "text" not in message or "from" not in message:
        return
    today = datetime.fromtimestamp(message["date"], timezone.utc).date()
    reply = tracker.respond(message["from"]["id"], message["text"], today)
    bot.reply(chat["id"], reply)


def retry_delay(error):
    return max(1, error.retry_after or 5)


def poll(bot, tracker):
    while True:
        try:
            bot.configure_profile()
            bot.call("deleteWebhook", drop_pending_updates=False)
            break
        except TelegramError as error:
            if not error.retryable:
                raise
            logging.warning("%s. Retrying setup.", error)
            time.sleep(retry_delay(error))

    logging.info("xwin is ready.")
    offset = 0
    while True:
        try:
            updates = bot.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message"])
        except TelegramError as error:
            if not error.retryable:
                raise
            logging.warning("%s. Retrying polling.", error)
            time.sleep(retry_delay(error))
            continue

        for update in updates:
            try:
                handle_update(bot, tracker, update)
            except TelegramError as error:
                if error.status != 400:
                    raise
                logging.warning("Telegram rejected a reply for update %s.", update["update_id"])
            offset = update["update_id"] + 1


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Set BOT_TOKEN to the token for your xwin bot.")
    path = Path(os.environ.get("XWIN_DB_PATH", "data/xwin.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(path)) as db:
            poll(Telegram(token), GoalTracker(db))
    except KeyboardInterrupt:
        logging.info("xwin stopped.")
    except TelegramError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
