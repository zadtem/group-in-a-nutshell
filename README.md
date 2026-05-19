# Telegram Group Summarizer Bot

A Telegram bot that stores incoming group messages and summarizes the last **x** hours when users run:

`/summarize x`

Example:

`/summarize 8`

## Features

- Collects text messages from group/supergroup chats.
- Saves messages in SQLite with reply metadata.
- Summarizes last `x` hours using an LLM.
- Designed to handle mixed-language chats (Amharic, Romanized Amharic, English).
- Highlights **popular threads** by using reply relationships.

## Important Telegram Limitation

Telegram bots **cannot fetch full historical group history on demand** through the Bot API.
This bot summarizes what it has seen and stored while it was in the group and running.

## Quick Start

1. Create and activate a virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Copy env file and fill secrets:

```bash
cp .env.example .env
```

4. Set values in `.env`:
   - `TELEGRAM_BOT_TOKEN`
   - `LLM_API_KEY`
   - Optional: `LLM_BASE_URL`, `LLM_MODEL`, `DB_PATH`

5. Run:

```bash
python bot.py
```

## Free Model Recommendation

Default config uses OpenRouter with:

- `openrouter/free` (recommended for zero-cost and automatic free-model routing)

Alternative specific free model to try:

- `google/gemma-4-31b-it:free`

You can switch to any OpenAI-compatible provider/model by changing:

- `LLM_BASE_URL`
- `LLM_MODEL`

## Command

- `/summarize <hours>` where `hours` is an integer in `[1, 168]`.


## Security Note

- Do **not** commit real bot tokens or API keys to git. Keep them only in local `.env`.
- If a token was shared publicly, rotate/regenerate it immediately in BotFather/OpenRouter dashboard.
