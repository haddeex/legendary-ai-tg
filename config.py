"""All settings come from environment variables (or a local .env file)."""
import hashlib
import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


def env(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def env_int(name: str, default: int) -> int:
    return int(env(name, str(default)))


def env_ids(name: str) -> frozenset:
    return frozenset(int(x) for x in env(name).replace(" ", "").split(",") if x)


@dataclass(frozen=True)
class Provider:
    label: str
    api_key: str
    model: str
    base_url: str | None
    vision: bool
    anthropic: bool = False


# key: (label, env prefix, default model, default base URL, can read images)
PROVIDERS = {
    "gemini": ("Gemini", "GEMINI", "gemini-3.5-flash-lite",
               "https://generativelanguage.googleapis.com/v1beta/openai/", True),
    "groq": ("Groq", "GROQ", "openai/gpt-oss-120b", "https://api.groq.com/openai/v1", False),
    "openai": ("OpenAI", "OPENAI", "gpt-6-luna", None, True),
    "claude": ("Claude", "ANTHROPIC", "claude-haiku-5-5", None, True),
    "openrouter": ("OpenRouter", "OPENROUTER", "openrouter/free", "https://openrouter.ai/api/v1", True),
    "custom": ("Custom", "CUSTOM", "", None, False),
}


class Settings:
    def __init__(self):
        load_dotenv()
        self.token = env("TELEGRAM_BOT_TOKEN")
        if not self.token:
            raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Copy .env.example to .env and fill it in.")

        self.providers = {}
        for key, (label, prefix, model, base_url, vision) in PROVIDERS.items():
            api_key = env(f"{prefix}_API_KEY")
            model = env(f"{prefix}_MODEL", model)
            base_url = env(f"{prefix}_BASE_URL", base_url or "") or None
            if api_key and model and (key != "custom" or base_url):
                self.providers[key] = Provider(label, api_key, model, base_url, vision, key == "claude")
        if not self.providers:
            raise SystemExit("Add at least one AI key: GEMINI_API_KEY, GROQ_API_KEY, OPENAI_API_KEY, "
                             "ANTHROPIC_API_KEY or OPENROUTER_API_KEY.")
        # Free models get overloaded (503) or run out of quota one by one, so keep spares
        if "gemini" in self.providers:
            main = self.providers["gemini"]
            spares = env("GEMINI_FALLBACK_MODELS", "gemini-3.1-flash-lite,gemini-3.8-flash").split(",")
            for number, model in enumerate((m.strip() for m in spares), 2):
                if model and model != main.model:
                    self.providers[f"gemini_{number}"] = Provider("Gemini", main.api_key, model, main.base_url, True)
        default = env("DEFAULT_PROVIDER")
        self.default_provider = default if default in self.providers else next(iter(self.providers))

        self.admin_ids = env_ids("ADMIN_IDS")
        self.allowed_ids = env_ids("ALLOWED_USER_IDS")
        self.database_url = env("DATABASE_URL")
        self.sqlite_path = env("SQLITE_PATH", "data/bot.db")
        self.tz = ZoneInfo(env("TIMEZONE", "Asia/Kolkata"))

        self.free_limit = env_int("FREE_DAILY_LIMIT", 25)
        self.premium_limit = env_int("PREMIUM_DAILY_LIMIT", 500)
        self.premium_stars = env_int("PREMIUM_STARS", 150)
        self.premium_days = env_int("PREMIUM_DAYS", 30)
        self.referral_bonus = env_int("REFERRAL_BONUS", 10)
        self.image_cost = env_int("IMAGE_COST", 5)
        self.rate_per_minute = env_int("RATE_PER_MINUTE", 15)
        self.history_limit = env_int("HISTORY_MESSAGES", 20)
        self.support_contact = env("SUPPORT_CONTACT", "the bot owner")
        self.developer = env("DEVELOPER", self.support_contact)
        # Users must join this channel before using the bot. FORCE_CHANNEL=off disables that.
        channel = env("FORCE_CHANNEL", "@quitsoulbot")
        self.channel = "" if channel.lower() == "off" else channel
        self.channel_link = env("CHANNEL_LINK", "https://t.me/quitsoulbot")

        self.port = env_int("PORT", 0)
        mode = env("BOT_MODE", "auto")
        url = env("WEBHOOK_URL", env("RENDER_EXTERNAL_URL")).rstrip("/")
        if mode == "webhook" and not url:
            raise SystemExit("BOT_MODE=webhook needs WEBHOOK_URL=https://your-domain")
        self.webhook_url = url if mode != "polling" else ""
        if self.webhook_url and not self.port:
            self.port = 8080
        self.webhook_secret = env("WEBHOOK_SECRET", hashlib.sha256(self.token.encode()).hexdigest()[:40])
        self.telegram_api = env("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
