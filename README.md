# TG AI Bot by quitsoy

Python 3.11+ · python-telegram-bot · SQLite or PostgreSQL

## Features
- **AI chat** with live streaming replies and memory per chat
- **Multi-model:** Gemini, Groq, OpenAI, Claude, OpenRouter or any OpenAI-compatible API, with automatic fallback
- **Vision, voice notes, voice replies, documents** (PDF, DOCX, CSV, code)
- **Tools:** image generation, web search with sources, link summaries, translation, reminders, chat export
- **6 personas** plus custom instructions per chat
- **Groups:** replies when mentioned; only admins change settings
- **Business:** daily credits, referrals, redeem codes, forced channel join, Premium via Telegram Stars, refunds
- **Admin:** stats, broadcast, ban/unban, grant premium
- **Ops:** polling or webhook, health check, Docker, Render, systemd

## Start here
1. [SETUP.md](SETUP.md) – keys and running on your computer
2. [DEPLOY.md](DEPLOY.md) – putting it online

## Layout
All files sit in one folder. `bot.py` is the entry point.

To add a persona, edit `PERSONAS` in `chat.py`.
