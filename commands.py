"""Menus, settings and account commands."""
import io
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.helpers import create_deep_linked_url

from chat import PERSONAS
from common import argument, can_configure, daily_limit, deps, guard, is_member, say, send_promo

HELP = """What I can do

💬 Just send a message, photo, voice note or file (PDF, DOCX, code, CSV)

/menu – buttons for everything
/new – fresh conversation
/model – choose the AI model
/persona – choose a personality
/system <text> – custom instructions ("off" to clear)
/voice – voice replies on/off
/imagine <prompt> – generate an image
/search <query> – web search with sources
/summarize <link> – summarise a page, text or reply
/translate <language> <text> – translate (or reply to a message)
/remind 10m <text> – reminders (also 2h, 1d, 18:30, 2027-01-01 09:00)
/reminders, /delreminder <id>
/export – download chat history
/cleardoc – forget the uploaded file
/usage – credits left
/invite – earn bonus credits
/redeem <code> – add bonus credits
/channel – free credit drops
/premium – upgrade with Telegram Stars
/paysupport, /terms, /id, /developer

In groups, mention me or reply to my message."""


def menu() -> InlineKeyboardMarkup:
    button = InlineKeyboardButton
    return InlineKeyboardMarkup([
        [button("🧠 Model", callback_data="menu:model"), button("🎭 Persona", callback_data="menu:persona")],
        [button("🆕 New chat", callback_data="menu:new"), button("📊 Usage", callback_data="menu:usage")],
        [button("🎁 Free Credits", callback_data="menu:channel")],
        [button("❓ Help", callback_data="menu:help"), button("👨‍💻 Developer", callback_data="menu:developer")],
    ])


def credit(context) -> str:
    return f"👨‍💻 Developer: {deps(context).settings.developer}"


async def developer(update: Update, context):
    if await guard(update, context):
        await say(update, credit(context))


async def channel(update: Update, context):
    if await guard(update, context, join=False):
        await send_promo(update, context)


async def start(update: Update, context):
    user = await guard(update, context, join=False)  # register and apply the referral first
    if not user:
        return
    d = deps(context)
    arg = argument(update)
    if user["is_new"] and arg.startswith("ref_") and arg[4:].isdigit():
        referrer = await d.db.user(int(arg[4:]))
        if referrer and referrer["id"] != user["id"]:
            bonus = d.settings.referral_bonus
            for uid in (referrer["id"], user["id"]):
                await d.db.set_user(uid, bonus=(await d.db.user(uid))["bonus"] + bonus)
            await say(update, f"🎁 Invite applied: you both got {bonus} bonus credits.")
    if user["id"] not in d.settings.admin_ids and user["premium_until"] <= time.time() \
            and not await is_member(context, user["id"]):
        await send_promo(update, context, "🔒 Join our channel first to use the bot.\n\n", verify=True)
        return
    await say(update, f"👋 Hi {update.effective_user.first_name}! I'm your AI assistant.\n"
                      "Send me text, a photo, a voice note or a document."
                      f"\n\n{credit(context)}", reply_markup=menu())


async def help_command(update: Update, context):
    if await guard(update, context):
        await say(update, f"{HELP}\n\n{credit(context)}")


async def menu_command(update: Update, context):
    if await guard(update, context):
        await say(update, "Choose an option:", reply_markup=menu())


async def my_id(update: Update, context):
    if await guard(update, context, join=False):
        await say(update, f"Your user ID: {update.effective_user.id}\nChat ID: {update.effective_chat.id}")


async def show_models(update: Update, context, user: dict):
    d = deps(context)
    current = user["provider"] if user["provider"] in d.llm.providers else d.llm.default
    rows = [[InlineKeyboardButton(f"{'✅ ' if key == current else ''}{p.label} · {p.model}",
                                  callback_data=f"model:{key}")] for key, p in d.llm.providers.items()]
    await say(update, "Choose your AI model:", reply_markup=InlineKeyboardMarkup(rows))


async def show_personas(update: Update, context):
    current = (await deps(context).db.chat(update.effective_chat.id))["persona"]
    buttons = [InlineKeyboardButton(("✅ " if key == current else "") + label, callback_data=f"persona:{key}")
               for key, (label, _) in PERSONAS.items()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    await say(update, "Choose a persona:", reply_markup=InlineKeyboardMarkup(rows))


async def new_chat(update: Update, context):
    if not await can_configure(update, context):
        return
    await deps(context).db.clear_history(update.effective_chat.id)
    await say(update, "🆕 Fresh conversation started.")


async def credit_summary(context, uid: int) -> str:
    """The user's real balance: what is left today plus bonus credits."""
    d = deps(context)
    user = await d.db.user(uid)
    if uid in d.settings.admin_ids:
        return f"💳 Your credits: unlimited ♾ (admin)\nBonus credits saved: {user['bonus']}"
    limit = daily_limit(d, user)
    left, bonus = await d.db.remaining(uid, limit)
    plan = "⭐ Premium" if user["premium_until"] > time.time() else "Free"
    return (f"💳 Your credits: {left + bonus}\n\n• Today: {left} of {limit} (resets at midnight)\n"
            f"• Bonus: {bonus}\n\nPlan: {plan}")


async def show_usage(update: Update, context, user: dict):
    await say(update, await credit_summary(context, user["id"]))


async def model_command(update: Update, context):
    user = await guard(update, context)
    if user:
        await show_models(update, context, user)


async def persona_command(update: Update, context):
    if await guard(update, context):
        await show_personas(update, context)


async def new_command(update: Update, context):
    if await guard(update, context):
        await new_chat(update, context)


async def usage_command(update: Update, context):
    user = await guard(update, context)
    if user:
        await show_usage(update, context, user)


async def system_command(update: Update, context):
    if not await guard(update, context) or not await can_configure(update, context):
        return
    text, d = argument(update), deps(context)
    if not text:
        current = (await d.db.chat(update.effective_chat.id))["custom_prompt"]
        await say(update, f"Current instructions: {current or 'none'}\nUsage: /system <text> or /system off")
        return
    await d.db.set_chat(update.effective_chat.id, custom_prompt="" if text.lower() == "off" else text[:2000])
    await say(update, "✅ Instructions updated.")


async def voice_command(update: Update, context):
    user = await guard(update, context)
    if user:
        enabled = 0 if user["voice"] else 1
        await deps(context).db.set_user(user["id"], voice=enabled)
        await say(update, f"🔊 Voice replies {'ON' if enabled else 'OFF'}.")


async def cleardoc(update: Update, context):
    if await guard(update, context) and await can_configure(update, context):
        await deps(context).db.set_chat(update.effective_chat.id, doc_name="", doc_text="")
        await say(update, "🗑 Document removed.")


async def export(update: Update, context):
    if not await guard(update, context) or not await can_configure(update, context):
        return
    rows = await deps(context).db.history(update.effective_chat.id, 200)
    if not rows:
        await say(update, "Nothing to export yet.")
        return
    text = "\n\n".join(f"{r['role'].upper()}:\n{r['content']}" for r in rows)
    await update.effective_message.reply_document(io.BytesIO(text.encode()), filename="chat.txt")


async def invite(update: Update, context):
    user = await guard(update, context)
    if user:
        link = create_deep_linked_url(context.bot.username, f"ref_{user['id']}")
        bonus = deps(context).settings.referral_bonus
        await say(update, f"Share this link. You and your friend each get {bonus} bonus credits:\n{link}")


async def redeem(update: Update, context):
    user = await guard(update, context)
    if not user:
        return
    code = argument(update).upper().replace(" ", "")
    if not code:
        await say(update, "Usage: /redeem QS-XXXX-XXXX")
        return
    d = deps(context)
    result = await d.db.redeem(code, user["id"])
    if isinstance(result, int):
        await say(update, f"✅ {result} credits added.\n\n{await credit_summary(context, user['id'])}")
    else:
        await say(update, {"invalid": "❌ Invalid code.", "already": "You have already used this code.",
                           "finished": "This code has been fully used."}[result])


async def on_button(update: Update, context):
    query = update.callback_query
    if query.data == "joined:check":
        if await is_member(context, update.effective_user.id, fresh=True):
            await query.answer("✅ Thanks for joining!")
            await say(update, "✅ All set. Send your message.")
        else:
            await query.answer("You have not joined the channel yet.", show_alert=True)
        return
    await query.answer()
    user = await guard(update, context, rate=False)
    if not user:
        return
    kind, _, value = query.data.partition(":")
    d = deps(context)
    if kind == "model" and value in d.llm.providers:
        await d.db.set_user(user["id"], provider=value)
        await query.edit_message_text(f"✅ Model set to {d.llm.providers[value].label}.")
    elif kind == "persona" and value in PERSONAS:
        if await can_configure(update, context):
            await d.db.set_chat(update.effective_chat.id, persona=value)
            await query.edit_message_text(f"✅ Persona: {PERSONAS[value][0]}")
    elif value == "model":
        await show_models(update, context, user)
    elif value == "persona":
        await show_personas(update, context)
    elif value == "new":
        await new_chat(update, context)
    elif value == "usage":
        await show_usage(update, context, user)
    elif value == "help":
        await say(update, f"{HELP}\n\n{credit(context)}")
    elif value == "channel":
        await send_promo(update, context)
    elif value == "developer":
        await say(update, credit(context))
