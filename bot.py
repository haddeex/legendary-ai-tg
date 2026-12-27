"""Start the bot: python bot.py"""
import asyncio
import logging
import signal

from telegram import BotCommand, Update
from telegram.error import Forbidden, BadRequest, TelegramError
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, MessageHandler,
                          PreCheckoutQueryHandler, filters)

from config import Settings
from db import Database
import admin, chat, commands, payments, tools
from common import Deps
from llm import LLM
from media import Media
from server import start_server

log = logging.getLogger("bot")
UPDATES = ["message", "callback_query", "pre_checkout_query"]
MENU = [("menu", "Open the menu"), ("new", "Fresh conversation"), ("model", "Choose AI model"),
        ("persona", "Choose persona"), ("imagine", "Generate an image"), ("search", "Search the web"),
        ("summarize", "Summarise a link or text"), ("translate", "Translate"), ("remind", "Set a reminder"),
        ("voice", "Voice replies on/off"), ("usage", "Credits left"), ("premium", "Upgrade"), ("help", "All commands")]


async def on_error(update, context):
    log.error("Unhandled error", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text("⚠️ Something went wrong. Please try again.")
        except TelegramError:
            pass


def build(settings: Settings, db: Database) -> Application:
    builder = (Application.builder().token(settings.token).concurrent_updates(32)
               .base_url(f"{settings.telegram_api}/bot").base_file_url(f"{settings.telegram_api}/file/bot")
               .connection_pool_size(64).pool_timeout(20))
    if settings.webhook_url:
        builder = builder.updater(None)
    app = builder.build()
    app.bot_data["deps"] = Deps(settings, db, LLM(settings.providers, settings.default_provider), Media(settings))

    command_map = {
        "start": commands.start, "help": commands.help_command, "menu": commands.menu_command,
        "id": commands.my_id, "new": commands.new_command, "model": commands.model_command,
        "persona": commands.persona_command, "usage": commands.usage_command,
        "system": commands.system_command, "voice": commands.voice_command, "cleardoc": commands.cleardoc,
        "export": commands.export, "invite": commands.invite,
        "imagine": tools.imagine, "search": tools.search, "summarize": tools.summarize,
        "translate": tools.translate, "remind": tools.remind, "reminders": tools.reminders,
        "delreminder": tools.delreminder,
        "premium": payments.premium, "paysupport": payments.paysupport, "terms": payments.terms,
        "admin": admin.admin, "ban": admin.ban, "unban": admin.ban, "grant": admin.grant,
        "refund": admin.refund, "broadcast": admin.broadcast,
    }
    for name, handler in command_map.items():
        app.add_handler(CommandHandler(name, handler))
    app.add_handler(CallbackQueryHandler(commands.on_button))
    app.add_handler(PreCheckoutQueryHandler(payments.precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, payments.paid))
    app.add_handler(MessageHandler(filters.PHOTO, chat.on_photo))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, chat.on_voice))
    app.add_handler(MessageHandler(filters.Document.ALL, chat.on_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat.on_text))
    app.add_error_handler(on_error)
    return app


async def reminder_loop(app: Application):
    db = app.bot_data["deps"].db
    while True:
        try:
            for row in await db.due_reminders():
                try:
                    await app.bot.send_message(row["chat_id"], f"⏰ Reminder: {row['text']}")
                except (Forbidden, BadRequest) as error:
                    log.warning("Dropping reminder %s: %s", row["id"], error)
                except TelegramError as error:
                    log.warning("Reminder %s will be retried: %s", row["id"], error)
                    continue
                await db.execute("DELETE FROM reminders WHERE id=?", row["id"])
        except Exception:
            log.exception("Reminder loop error")
        await asyncio.sleep(10)


async def run(settings: Settings):
    db = Database(settings.database_url, settings.sqlite_path, settings.tz)
    await db.connect()
    app = build(settings, db)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows: Ctrl+C still stops the process
            pass
    runner = reminder_task = None
    try:
        async with app:
            await app.start()
            if settings.port:
                runner = await start_server(app, settings)
            if settings.webhook_url:
                await app.bot.set_webhook(f"{settings.webhook_url}/telegram", allowed_updates=UPDATES,
                                          secret_token=settings.webhook_secret)
            else:
                await app.updater.start_polling(allowed_updates=UPDATES)
            await app.bot.set_my_commands([BotCommand(*item) for item in MENU])
            reminder_task = asyncio.create_task(reminder_loop(app))
            log.info("@%s is running (%s mode, AI: %s)", app.bot.username,
                     "webhook" if settings.webhook_url else "polling", ", ".join(settings.providers))
            try:
                await stop.wait()
            finally:
                reminder_task.cancel()
                if app.updater and app.updater.running:
                    await app.updater.stop()
                await app.stop()  # the webhook stays registered so a sleeping host can be woken
    finally:
        if runner:
            await runner.cleanup()
        await db.close()


def main():
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs contain the bot token
    try:
        asyncio.run(run(Settings()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
