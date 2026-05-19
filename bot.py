import logging
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from dotenv import load_dotenv
from openai import OpenAI
from telegram import Update
from telegram.constants import ChatType
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()

logging.basicConfig(
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("group-summary-bot")


@dataclass
class Config:
    telegram_token: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    db_path: str


def load_config() -> Config:
    telegram_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    llm_api_key = os.getenv("LLM_API_KEY", "").strip()
    llm_base_url = os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1").strip()
    llm_model = os.getenv("LLM_MODEL", "openrouter/free").strip()
    db_path = os.getenv("DB_PATH", "messages.db").strip()

    missing = []
    if not telegram_token:
        missing.append("TELEGRAM_BOT_TOKEN")
    if not llm_api_key:
        missing.append("LLM_API_KEY")

    if missing:
        raise RuntimeError(f"Missing required env vars: {', '.join(missing)}")

    return Config(
        telegram_token=telegram_token,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
        db_path=db_path,
    )


class MessageStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    user_id INTEGER,
                    username TEXT,
                    full_name TEXT,
                    text TEXT NOT NULL,
                    reply_to_message_id INTEGER,
                    sent_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_chat_sent_at ON messages(chat_id, sent_at)"
            )
            conn.commit()

    def save_message(
        self,
        chat_id: int,
        message_id: int,
        user_id: Optional[int],
        username: Optional[str],
        full_name: str,
        text: str,
        reply_to_message_id: Optional[int],
        sent_at: datetime,
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO messages (
                    chat_id, message_id, user_id, username, full_name,
                    text, reply_to_message_id, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id,
                    message_id,
                    user_id,
                    username,
                    full_name,
                    text,
                    reply_to_message_id,
                    sent_at.replace(tzinfo=timezone.utc).isoformat(),
                ),
            )
            conn.commit()

    def get_messages_for_last_hours(self, chat_id: int, hours: int) -> list[sqlite3.Row]:
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                SELECT * FROM messages
                WHERE chat_id = ?
                  AND sent_at >= ?
                ORDER BY sent_at ASC
                """,
                (chat_id, since.isoformat()),
            )
            return cur.fetchall()


class Summarizer:
    def __init__(self, api_key: str, base_url: str, model: str) -> None:
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model

    def summarize(self, rows: list[sqlite3.Row], hours: int) -> str:
        if not rows:
            return (
                f"I couldn't find any stored messages from the last {hours} hour(s).\n"
                "Note: Telegram bots can only summarize messages they have observed while running."
            )

        lines = []
        for row in rows:
            when = row["sent_at"]
            author = row["username"] or row["full_name"] or "unknown"
            text = (row["text"] or "").strip().replace("\n", " ")
            reply = row["reply_to_message_id"]
            lines.append(
                f"msg_id={row['message_id']} reply_to={reply} author={author} at={when} text={text}"
            )

        transcript = "\n".join(lines)

        system_prompt = (
            "You are an expert multilingual group-chat analyst. "
            "The chat may contain English, Amharic script, and Romanized Amharic. "
            "Produce a concise summary in English, and preserve key original words/phrases when useful. "
            "Detect popular parent messages using reply relationships: a parent with many replies is likely popular. "
            "Output sections:\n"
            "1) Top themes\n"
            "2) Popular threads (include parent msg_id and why popular)\n"
            "3) Decisions / action items\n"
            "4) Notable sentiments or disagreements"
        )

        user_prompt = (
            f"Summarize the last {hours} hour(s) of this Telegram group. "
            "Below is the normalized transcript with metadata:\n\n"
            f"{transcript}"
        )

        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0.2,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        return response.choices[0].message.content or "No summary generated."


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not message.text:
        return

    chat = update.effective_chat
    if not chat or chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
        return

    store: MessageStore = context.application.bot_data["store"]
    user = update.effective_user

    store.save_message(
        chat_id=chat.id,
        message_id=message.message_id,
        user_id=user.id if user else None,
        username=user.username if user else None,
        full_name=user.full_name if user else "Unknown",
        text=message.text,
        reply_to_message_id=message.reply_to_message.message_id if message.reply_to_message else None,
        sent_at=message.date,
    )


async def summarize_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat:
        return

    if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
        await message.reply_text("Please use this command in a group chat.")
        return

    if not context.args:
        await message.reply_text("Usage: /summarize <hours>\nExample: /summarize 6")
        return

    try:
        hours = int(context.args[0])
        if hours <= 0 or hours > 168:
            raise ValueError
    except ValueError:
        await message.reply_text("Please provide a valid integer number of hours between 1 and 168.")
        return

    store: MessageStore = context.application.bot_data["store"]
    summarizer: Summarizer = context.application.bot_data["summarizer"]

    await message.reply_text(f"Summarizing the last {hours} hour(s)...")
    rows = store.get_messages_for_last_hours(chat.id, hours)
    summary = summarizer.summarize(rows, hours)
    await message.reply_text(summary[:4000])


def main() -> None:
    config = load_config()
    app = Application.builder().token(config.telegram_token).build()

    app.bot_data["store"] = MessageStore(config.db_path)
    app.bot_data["summarizer"] = Summarizer(
        api_key=config.llm_api_key,
        base_url=config.llm_base_url,
        model=config.llm_model,
    )

    app.add_handler(CommandHandler("summarize", summarize_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))

    logger.info("Bot started...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
