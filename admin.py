"""Owner-only commands. Set ADMIN_IDS in the environment."""
import asyncio
import logging
import re
import secrets

from telegram import Update
from telegram.error import Forbidden, RetryAfter, TelegramError

from common import argument, deps, is_group, say

log = logging.getLogger(__name__)


def admin_only(handler):
    async def wrapper(update: Update, context):
        if update.effective_user and update.effective_user.id in deps(context).settings.admin_ids:
            await handler(update, context)
    return wrapper


@admin_only
async def admin(update: Update, context):
    stats = await deps(context).db.stats()
    lines = "\n".join(f"{k}: {v}" for k, v in stats.items())
    await say(update, f"📊 Admin panel\n{lines}\n\n/broadcast <text>\n/ban <id>  /unban <id>\n"
                      "/grant <id> <days>\n/refund <id> <charge_id>\n"
                      "/gencode [NAME] <credits> [users]\n/codes  /delcode <code>")


@admin_only
async def ban(update: Update, context):
    target = argument(update)
    command = update.effective_message.text.split()[0].lstrip("/").split("@")[0]
    banned = int(command == "ban")
    done = target.isdigit() and await deps(context).db.set_user(int(target), banned=banned)
    await say(update, ("⛔ Banned." if banned else "✅ Unbanned.") if done else "User not found. Usage: /ban <id>")


@admin_only
async def grant(update: Update, context):
    parts, d = argument(update).split(), deps(context)
    if len(parts) != 2 or not all(p.isdigit() for p in parts) or not await d.db.user(int(parts[0])):
        await say(update, "Usage: /grant <user_id> <days> (the user must have started the bot)")
        return
    await d.db.add_premium(int(parts[0]), int(parts[1]))
    await say(update, f"⭐ Granted {parts[1]} days.")


@admin_only
async def refund(update: Update, context):
    parts, d = argument(update).split(), deps(context)
    row = len(parts) == 2 and await d.db.one(
        "SELECT * FROM payments WHERE charge_id=? AND refunded=0", parts[1])
    if not row or str(row["user_id"]) != parts[0]:
        await say(update, "No matching payment. Usage: /refund <user_id> <charge_id>")
        return
    try:
        await context.bot.refund_star_payment(row["user_id"], row["charge_id"])
    except TelegramError as error:
        await say(update, f"Refund failed: {error}")
        return
    await d.db.execute("UPDATE payments SET refunded=1 WHERE charge_id=?", row["charge_id"])
    user = await d.db.user(row["user_id"])
    await d.db.set_user(row["user_id"],
                        premium_until=max(0, user["premium_until"] - d.settings.premium_days * 86400))
    await say(update, "↩️ Stars refunded and premium time removed.")


async def _broadcast(bot, d, text: str, admin_id: int):
    sent = failed = 0
    for row in await d.db.fetch("SELECT id FROM users WHERE banned=0 AND blocked=0"):
        for _ in range(2):
            try:
                await bot.send_message(row["id"], text)
                sent += 1
            except RetryAfter as error:
                wait = error.retry_after
                await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
                continue
            except Forbidden:
                await d.db.set_user(row["id"], blocked=1)
                failed += 1
            except TelegramError as error:
                log.warning("Broadcast to %s failed: %s", row["id"], error)
                failed += 1
            break
        await asyncio.sleep(0.05)  # stay under Telegram's bulk-message limit
    await bot.send_message(admin_id, f"📣 Broadcast done: {sent} sent, {failed} failed.")


@admin_only
async def broadcast(update: Update, context):
    text = argument(update)
    if not text:
        await say(update, "Usage: /broadcast <text>")
        return
    context.application.create_task(_broadcast(context.bot, deps(context), text, update.effective_user.id))
    await say(update, "📣 Sending…")


def new_code() -> str:
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no look-alikes such as O/0 or I/1
    block = "".join(secrets.choice(letters) for _ in range(8))
    return f"QS-{block[:4]}-{block[4:]}"


@admin_only
async def gencode(update: Update, context):
    if is_group(update):
        await say(update, "Use this in a private chat, so codes don't leak.")
        return
    parts = argument(update).split()
    usage = ("Random codes: /gencode <credits> [users] [how many, max 50]\n"
             "Your own code: /gencode <NAME> <credits> [users]\n"
             "Examples: /gencode 100 1 5  or  /gencode DIWALI50 50 100")
    custom = parts.pop(0).upper() if parts and not parts[0].isdigit() else ""
    if custom and not re.fullmatch(r"[A-Z0-9_-]{4,32}", custom):
        await say(update, "A code name needs 4-32 letters, numbers, - or _\n\n" + usage)
        return
    if not 1 <= len(parts) <= (2 if custom else 3) or not all(p.isdigit() for p in parts):
        await say(update, usage)
        return
    credits, uses, count = [int(p) for p in parts] + [1] * (3 - len(parts))
    if not (1 <= credits <= 100_000 and 1 <= uses <= 100_000 and 1 <= count <= 50):
        await say(update, usage)
        return
    db = deps(context).db
    if custom:
        if not await db.add_code(custom, credits, uses):
            await say(update, f"{custom} already exists. Pick another name or /delcode {custom} first.")
            return
        codes = [custom]
    else:
        codes = [new_code() for _ in range(count)]
        for code in codes:
            await db.add_code(code, credits, uses)
    listed = "\n".join(f"<code>{code}</code>" for code in codes)
    await say(update, f"🎟 {credits} credits, {uses} user(s) per code\n\n{listed}\n\nUsers send: /redeem CODE",
              parse_mode="HTML")


@admin_only
async def codes(update: Update, context):
    if is_group(update):
        await say(update, "Use this in a private chat, so codes don't leak.")
        return
    rows = await deps(context).db.fetch("SELECT * FROM codes ORDER BY created DESC LIMIT 50")
    lines = [f"{r['code']} · {r['credits']} credits · used {r['used']}/{r['max_uses']}" for r in rows]
    await say(update, "\n".join(lines) or "No codes yet. Use /gencode.")


@admin_only
async def delcode(update: Update, context):
    code = argument(update).upper()
    db = deps(context).db
    done = await db.execute("DELETE FROM codes WHERE code=?", code)
    await db.execute("DELETE FROM redemptions WHERE code=?", code)  # so the name can be used afresh
    await say(update, "🗑 Code deleted." if done else "No such code. Usage: /delcode <code>")
