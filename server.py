"""Tiny web server: health check for hosts, plus the Telegram webhook."""
import hmac

from aiohttp import web
from telegram import Update


async def start_server(application, settings) -> web.AppRunner:
    async def health(_request):
        return web.json_response({"ok": True})

    async def webhook(request):
        supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(supplied.encode(), settings.webhook_secret.encode()):
            return web.Response(status=403)
        await application.update_queue.put(Update.de_json(await request.json(), application.bot))
        return web.Response()

    server = web.Application(client_max_size=2 * 1024 * 1024)
    server.router.add_get("/", health)
    server.router.add_get("/healthz", health)
    if settings.webhook_url:
        server.router.add_post("/telegram", webhook)
    runner = web.AppRunner(server, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", settings.port).start()
    return runner
