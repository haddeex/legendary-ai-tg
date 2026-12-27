"""Premium plan paid with Telegram Stars (currency XTR, no payment provider needed)."""
import logging
from datetime import datetime

from telegram import LabeledPrice, Update
from telegram.error import TelegramError

from common import deps, guard, is_group, say

log = logging.getLogger(__name__)


async def premium(update: Update, context):
    if not await guard(update, context):
        return
    s = deps(context).settings
    if is_group(update):
        await say(update, "Message me privately to buy Premium.")
        return
    await update.effective_message.reply_invoice(
        title="Premium",
        description=f"{s.premium_limit} credits per day for {s.premium_days} days. One-time payment, see /terms.",
        payload=f"premium:{s.premium_days}", currency="XTR", provider_token="",
        prices=[LabeledPrice(f"Premium ({s.premium_days} days)", s.premium_stars)])


async def precheckout(update: Update, context):
    query, s = update.pre_checkout_query, deps(context).settings
    valid = (query.invoice_payload == f"premium:{s.premium_days}" and query.currency == "XTR"
             and query.total_amount == s.premium_stars)
    buyer = await deps(context).db.user(query.from_user.id)
    valid = valid and not (buyer and buyer["banned"])
    await query.answer(ok=valid, error_message=None if valid else "This offer isn't available. Send /premium again.")


async def paid(update: Update, context):
    d, payment, user = deps(context), update.effective_message.successful_payment, update.effective_user
    await d.db.ensure_user(user.id, user.username, user.full_name)
    charge = payment.telegram_payment_charge_id
    if not await d.db.record_payment(charge, user.id, payment.total_amount):
        return  # the same payment delivered twice
    days = int(payment.invoice_payload.split(":")[1])
    until = await d.db.add_premium(user.id, days)
    await say(update, f"⭐ Premium active until {datetime.fromtimestamp(until, d.settings.tz):%d %b %Y}. Thank you!")
    for admin in d.settings.admin_ids:
        try:
            await context.bot.send_message(admin, f"💰 {payment.total_amount} Stars from {user.id}\nCharge: {charge}")
        except TelegramError as error:
            log.warning("Could not notify admin: %s", error)


async def paysupport(update: Update, context):
    if await guard(update, context, join=False):
        contact = deps(context).settings.support_contact
        await say(update, f"Payment problem? Contact {contact} with your user ID ({update.effective_user.id}) "
                          "and payment date. Refunds are reviewed case by case.")


async def terms(update: Update, context):
    if await guard(update, context, join=False):
        s = deps(context).settings
        await say(update, f"Terms: Premium costs {s.premium_stars} Stars for {s.premium_days} days and does not "
                          "renew automatically. AI answers can be wrong, so verify important information. "
                          "Messages are processed by third-party AI providers. Don't send sensitive data. "
                          f"Support and refunds: {s.support_contact}.")
