"""Shared helpers: access control, rate limit, quota and live (streaming) replies."""
import asyncio
import logging
import time
from collections import defaultdict, deque

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ChatType
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import ContextTypes

from formatting import md_to_html, split_text

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


PROMO = """🚨 ATTENTION! DON'T MISS OUT! 🚨
🎁 FREE DAILY CREDITS ARE WAITING FOR YOU!
💎 Join our official broadcast channel today to stay updated with:
✅ Daily FREE Credit Drops
🎉 Exclusive Bonus Rewards
🔥 Special Offers & Announcements
⏳ Don't wait until you miss the next reward!
👇 JOIN THE CHANNEL NOW!
🔗 {link}
🤖 Bot: @quitsoulaibot
🚀 Join today. Stay updated. Claim your rewards!"""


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
        self.members, self.join_warned = {}, False  # channel membership cache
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


async def send_promo(update: Update, context, header: str = "", verify: bool = False):
    link = deps(context).settings.channel_link
    rows = [[InlineKeyboardButton("📢 Join Channel", url=link)]]
    if verify:
        rows.append([InlineKeyboardButton("✅ I have joined", callback_data="joined:check")])
    await say(update, header + PROMO.format(link=link), reply_markup=InlineKeyboardMarkup(rows))


async def is_member(context, uid: int, fresh: bool = False) -> bool:
    """Has this user joined the channel? The bot must be an admin there to know."""
    d = deps(context)
    if not d.settings.channel or (not fresh and d.members.get(uid, 0) > time.monotonic()):
        return True
    try:
        member = await context.bot.get_chat_member(d.settings.channel, uid)
        joined = member.status in ("member", "administrator", "creator") or (
            member.status == "restricted" and member.is_member)
    except TelegramError as error:
        text = str(error).lower()
        if "user not found" not in text and "participant" not in text:
            # the setup is wrong, so let people in rather than locking everyone out
            log.warning("Force join check failed: %s", error)
            if not d.join_warned:
                d.join_warned = True
                for admin in d.settings.admin_ids:
                    try:
                        await context.bot.send_message(admin, "⚠️ Force join is not working. Add me as an admin "
                                                              f"in {d.settings.channel}. ({error})")
                    except TelegramError:
                        pass
            return True
        joined = False
    if joined:
        d.members[uid] = time.monotonic() + 600
    return joined


async def guard(update: Update, context, rate: bool = True, join: bool = True) -> dict | None:
    """Register the user and apply ban, allow-list, rate limit and channel checks."""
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
    # paying users are never blocked by the channel check
    if join and user["premium_until"] <= time.time() and not await is_member(context, person.id):
        await send_promo(update, context, "🔒 Join our channel first to use the bot.\n\n", verify=True)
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
        await send_promo(update, context, "🚫 Not enough credits left for today.\n"
                                          "⭐ /premium for more, 🎟 /redeem a code, or /invite friends.\n\n")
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
