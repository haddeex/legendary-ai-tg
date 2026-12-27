"""Shared helpers: access control, rate limit, quota and live (streaming) replies."""
import asyncio
import logging
import time
from collections import defaultdict, deque

from telegram import LinkPreviewOptions, Update
from telegram.constants import ChatType
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import ContextTypes

from formatting import md_to_html, split_text

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


class RateLimiter:
    def __init__(self, per_minute: int):
        self.per_minute, self.hits = per_minute, defaultdict(deque)

    def allow(self, uid: int) -> bool:
        now, hits = time.monotonic(), self.hits[uid]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return False
        hits.append(now)
        return True


class Deps:
    def __init__(self, settings, db, llm, media):
        self.settings, self.db, self.llm, self.media = settings, db, llm, media
        self.limiter = RateLimiter(settings.rate_per_minute)
        self.locks = defaultdict(asyncio.Lock)  # one conversation turn at a time per chat


def deps(context: ContextTypes.DEFAULT_TYPE) -> Deps:
    return context.application.bot_data["deps"]


def is_group(update: Update) -> bool:
    return update.effective_chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)


def argument(update: Update) -> str:
    """Everything after the command, newlines preserved."""
    parts = (update.effective_message.text or "").split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


async def say(update: Update, text: str, **kwargs):
    kwargs.setdefault("link_preview_options", NO_PREVIEW)
    return await update.effective_message.reply_text(text, **kwargs)


async def guard(update: Update, context, rate: bool = True) -> dict | None:
    """Register the user and apply ban, allow-list and rate limit checks."""
    person, d = update.effective_user, deps(context)
    if not person or person.is_bot or not update.effective_message:
        return None
    user = await d.db.ensure_user(person.id, person.username, person.full_name)
    if person.id in d.settings.admin_ids:
        return user
    if user["banned"]:
        return None
    if d.settings.allowed_ids and person.id not in d.settings.allowed_ids:
        await say(update, "🔒 This is a private bot.")
        return None
    if rate and not d.limiter.allow(person.id):
        await say(update, "⏳ Too many messages. Wait a minute and try again.")
        return None
    return user


def daily_limit(d: Deps, user: dict) -> int:
    return d.settings.premium_limit if user["premium_until"] > time.time() else d.settings.free_limit


async def charge(update, context, user: dict, cost: int = 1) -> str | None:
    d = deps(context)
    if user["id"] in d.settings.admin_ids:
        return "admin"
    source = await d.db.consume(user["id"], daily_limit(d, user), cost)
    if not source:
        await say(update, "🚫 Not enough credits left for today.\n⭐ /premium for more, 🎟 /redeem a code, or /invite friends.")
    return source


async def has_credit(context, user: dict) -> bool:
    d = deps(context)
    if user["id"] in d.settings.admin_ids:
        return True
    return sum(await d.db.remaining(user["id"], daily_limit(d, user))) > 0


async def can_configure(update: Update, context) -> bool:
    """In groups only admins may change settings."""
    if not is_group(update) or update.effective_user.id in deps(context).settings.admin_ids:
        return True
    member = await update.effective_chat.get_member(update.effective_user.id)
    if member.status in ("administrator", "creator"):
        return True
    await say(update, "Only group admins can change this.")
    return False


async def _deliver(action, text: str):
    """Send or edit as HTML; fall back to plain text and respect flood limits."""
    for attempt in range(3):
        try:
            return await action(md_to_html(text), parse_mode="HTML", link_preview_options=NO_PREVIEW)
        except RetryAfter as error:
            wait = error.retry_after
            await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 0.5)
        except BadRequest as error:
            if "not modified" in str(error).lower():
                return None
            log.warning("HTML rejected, sending plain text: %s", error)
            return await action(text, link_preview_options=NO_PREVIEW)


class LiveReply:
    """A placeholder message that fills up while the model is writing."""
    def __init__(self, update: Update):
        self.source = update.effective_message
        self.interval = 3.0 if is_group(update) else 1.2
        self.message, self.last = None, 0.0

    async def start(self):
        self.message = await self.source.reply_text("💭 Thinking…")

    async def update(self, text: str):
        if time.monotonic() - self.last < self.interval or not text.strip():
            return
        self.last = time.monotonic()
        try:
            await self.message.edit_text(text[-3500:] + " ▌", link_preview_options=NO_PREVIEW)
        except TelegramError as error:  # previews are optional
            log.debug("preview skipped: %s", error)

    async def finish(self, text: str):
        first, *rest = split_text(text) or ["(empty reply)"]
        await _deliver(self.message.edit_text, first)
        for chunk in rest:
            await _deliver(self.source.reply_text, chunk)

    async def fail(self, text: str):
        await self.message.edit_text(f"⚠️ {text}")
