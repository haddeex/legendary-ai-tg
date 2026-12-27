# Deployment

Run only **one** copy per bot token.

## Option A: Render free + Supabase (good for testing)
1. Push this folder to a **private** GitHub repo (`.env` is already ignored):

       git init && git add . && git commit -m "AI bot"
       git branch -M main
       git remote add origin <your-repo-url>
       git push -u origin main

2. Create a Supabase project. Click **Connect** and copy the **Session pooler** connection string (the direct one is IPv6 and may not connect from Render). Put your database password into it.
3. In Render: **New → Blueprint** → select the repo. Enter the secrets; `DATABASE_URL` is the Supabase string. Keys you don't have can stay empty.
4. The logs should show `@yourbot is running (webhook mode`. Send `/start`.

Webhook mode is automatic on Render web services. For OpenAI, Claude or OpenRouter, add the key under **Environment**.

Free plan limits:
- The service sleeps after 15 minutes without traffic. The next message wakes it in about a minute.
- **Reminders can arrive late** while it sleeps.
- Local files are erased, so keep `DATABASE_URL` set. (Render's own free Postgres expires after 30 days.)

## Option B: Render always-on (production)
Change the service to a paid instance type. Nothing else changes, and it no longer sleeps.

## Option C: VPS with Docker (always-on)
    # install Docker first, then upload and unzip the project
    cp env.example .env && nano .env
    docker compose up -d --build
    docker compose logs -f

Polling mode needs no domain or open port. Data is kept in the `bot-data` volume.
Update: replace the files (keep `.env`), then `docker compose up -d --build`.

## Option D: VPS with systemd
    sudo useradd -r aibot
    sudo mkdir -p /opt/ai-telegram-bot && sudo cp -r . /opt/ai-telegram-bot
    cd /opt/ai-telegram-bot
    sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
    sudo cp env.example .env && sudo nano .env
    sudo chown -R aibot /opt/ai-telegram-bot && sudo chmod 600 .env
    sudo cp ai-bot.service /etc/systemd/system/
    sudo systemctl enable --now ai-bot
    journalctl -u ai-bot -f

## Before you go public
- Set `ADMIN_IDS` and `SUPPORT_CONTACT`.
- Set spending limits on any paid AI account.
- If a token or key ever leaks, revoke it (`/revoke` in BotFather).
