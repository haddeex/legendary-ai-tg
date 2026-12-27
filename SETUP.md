# Setup

## 1. Create the bot
1. In Telegram open **@BotFather**, send `/newbot`, and copy the token.
2. For groups: `/setprivacy` → your bot → **Disable**, so it can see @mentions. If the bot is already in a group, remove and re-add it.

## 2. Get an AI key (one is enough)
| Provider | Where | Notes |
|---|---|---|
| Gemini | https://aistudio.google.com/apikey | Free tier for the default model. Free-tier content is used by Google to improve its products. |
| Groq | https://console.groq.com/keys | Fast; also handles voice transcription. |
| OpenAI | https://platform.openai.com/api-keys | Paid. |
| Claude | https://platform.claude.com | Paid. |
| OpenRouter | https://openrouter.ai/keys | Many models behind one key. |

Model names change often. If a provider starts failing, set its `..._MODEL` variable to a current one.

## 3. Run it
Linux / macOS:

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    cp env.example .env        # then fill it in
    python bot.py

Windows (PowerShell):

    py -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    copy env.example .env      # then fill it in
    python bot.py

## 4. Make yourself admin
Send `/id` to the bot, put the number in `ADMIN_IDS`, and restart. `/admin` now works.

## What each feature needs
| Feature | Needs |
|---|---|
| Chat, documents | Any AI key |
| Photos | Gemini, OpenAI, Claude or OpenRouter |
| Voice notes | Groq or Gemini key |
| `/voice` replies | Nothing. Uses `edge-tts`, an unofficial free service that can break; text replies still arrive. |
| `/imagine` | Gemini or OpenAI key **with billing enabled** |
| `/search` | Works without a key (DuckDuckGo, sometimes rate limited). Set `TAVILY_API_KEY` for reliability. |
| Premium | Nothing extra. Telegram Stars needs no payment provider token. |

## Selling Premium
Telegram requires Stars (not Razorpay or cards) for digital goods sold inside bots. Before launch: set `SUPPORT_CONTACT`, edit the `/terms` text in `payments.py`, buy once yourself, then test `/refund <user_id> <charge_id>`.

## Troubleshooting
| Problem | Fix |
|---|---|
| `Conflict: terminated by other getUpdates request` | The bot is running twice. Stop one copy. |
| Silent in groups | Disable privacy mode (step 1) and mention the bot. |
| "AI service is unavailable" | Check the log: wrong key, quota used up, or retired model name. |
| `/imagine` fails | Enable billing, or check `IMAGE_MODEL`. |
| Scanned PDF gives no text | Send the pages as photos. |
