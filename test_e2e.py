"""Offline end-to-end test: runs the real bot against fake Telegram and AI servers.

    python test_e2e.py        (set DATABASE_URL to also test PostgreSQL)
"""
import asyncio
import base64
import json
import os
import re
import socket
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
TOKEN = "123:TEST"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
BOT = {"id": 999, "is_bot": True, "first_name": "Test", "username": "test_bot"}
calls, queue, counter = [], [], [0]
OUTSIDERS = set()  # users who have not joined the channel


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def next_id():
    counter[0] += 1
    return counter[0]


# ---------------- fake Telegram ----------------
async def telegram(request):
    method = request.match_info["method"]
    data = {k: (v if isinstance(v, str) else "<file>") for k, v in (await request.post()).items()}
    if method == "getUpdates":
        offset = int(data.get("offset", 0))
        queue[:] = [u for u in queue if u["update_id"] >= offset]
        if not queue:
            await asyncio.sleep(0.1)
        return web.json_response({"ok": True, "result": queue})
    calls.append((method, data))
    if method == "getMe":
        result = BOT
    elif method == "getFile":
        result = {"file_id": data["file_id"], "file_unique_id": "x", "file_path": data["file_id"]}
    elif method == "getChatMember":
        uid, channel = int(data["user_id"]), data["chat_id"].startswith("@")
        if channel and uid == 501:  # what Telegram says when the bot is not a channel admin
            return web.json_response({"ok": False, "error_code": 400,
                                      "description": "Bad Request: member list is inaccessible"}, status=400)
        status = "left" if channel and uid in OUTSIDERS else "member"
        result = {"status": status, "user": {"id": uid, "is_bot": False, "first_name": "M"}}
    elif method.startswith("send") and method != "sendChatAction" or method == "editMessageText":
        chat = int(data.get("chat_id", 1))
        result = {"message_id": next_id(), "date": int(time.time()), "from": BOT,
                  "chat": {"id": chat, "type": "private" if chat > 0 else "supergroup"}, "text": data.get("text", "")}
    else:
        result = True
    return web.json_response({"ok": True, "result": result})


async def telegram_file(request):
    name = request.match_info["name"]
    return web.Response(body={"doc": b"Launch date is 5 March.", "img": PNG}.get(name, b"OggS-fake"))


# ---------------- fake AI services ----------------
async def sse(request, events):
    response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await response.prepare(request)
    for event in events:
        await response.write(event.encode())
    return response


async def openai_chat(request):
    body = await request.json()
    if body["model"] == "bad":
        return web.json_response({"error": {"message": "down"}}, status=500)
    messages = body["messages"]
    last = messages[-1]["content"]
    if isinstance(last, list):
        last = "IMAGE-SEEN " + last[-1]["text"]
    if "Launch date" in messages[0]["content"]:
        last = "DOC-SEEN " + last
    reply = f"**ok** `a<b` turns={len(messages) - 1} :: {last}"
    chunks = [{"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
               "choices": [{"index": 0, "delta": {"content": part}}]} for part in (reply[:9], reply[9:])]
    return await sse(request, [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"])


async def claude_chat(request):
    message = {"id": "m", "type": "message", "role": "assistant", "content": [], "model": "c",
               "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "CLAUDE-OK"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
         "usage": {"output_tokens": 2}},
        {"type": "message_stop"},
    ]
    return await sse(request, [f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events])


async def transcribe(_):
    return web.json_response({"text": "hello from voice"})


async def gemini_image(_):
    part = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(PNG).decode()}}
    return web.json_response({"candidates": [{"content": {"parts": [part]}}]})


async def tavily(_):
    return web.json_response({"results": [{"title": "News", "url": "https://example.com/a", "content": "text"}]})


# ---------------- test driver ----------------
def user(uid):
    return {"id": uid, "is_bot": False, "first_name": f"U{uid}"}


def message(uid=100, chat=None, **fields):
    chat = chat or uid
    text = fields.get("text", "")
    if text.startswith("/"):
        fields["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    return {"message": {"message_id": next_id(), "date": int(time.time()), "from": user(uid),
                        "chat": {"id": chat, "type": "private" if chat > 0 else "supergroup", "title": "g"},
                        **fields}}


def button(data, uid=100):
    inner = message(uid, text="menu")["message"] | {"from": BOT}
    return {"callback_query": {"id": "c", "from": user(uid), "chat_instance": "1", "data": data, "message": inner}}


async def expect(start, needle, method="", timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        for name, data in calls[start:]:
            if (not method or name == method) and needle in json.dumps(data, ensure_ascii=False):
                return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"expected {method} {needle!r}, got {calls[start:][-6:]}")


async def push(update, needle, method=""):
    start = len(calls)
    queue.append({"update_id": next_id(), **update})
    return await expect(start, needle, method)


async def start_bot(env):
    return await asyncio.create_subprocess_exec(sys.executable, "bot.py", cwd=ROOT, env=env)


async def main():
    api_port, bot_port = free_port(), free_port()
    api = f"http://127.0.0.1:{api_port}"
    app = web.Application()
    app.router.add_post("/bot" + TOKEN + "/{method}", telegram)
    app.router.add_get("/file/bot" + TOKEN + "/{name}", telegram_file)
    app.router.add_post("/v1/chat/completions", openai_chat)
    app.router.add_post("/v1/messages", claude_chat)
    app.router.add_post("/v1/audio/transcriptions", transcribe)
    app.router.add_post("/v1beta/models/{model}", gemini_image)
    app.router.add_post("/search", tavily)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", api_port).start()

    tmp = tempfile.mkdtemp()
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    env.update(
        TELEGRAM_BOT_TOKEN=TOKEN, TELEGRAM_API_BASE=api, ADMIN_IDS="1", SQLITE_PATH=f"{tmp}/bot.db",
        GEMINI_API_KEY="k", GEMINI_BASE_URL=f"{api}/v1", GEMINI_MODEL="g", GEMINI_NATIVE_URL=f"{api}/v1beta",
        GROQ_API_KEY="k", GROQ_BASE_URL=f"{api}/v1", GROQ_MODEL="bad",
        ANTHROPIC_API_KEY="k", ANTHROPIC_BASE_URL=api, DEFAULT_PROVIDER="gemini",
        TAVILY_API_KEY="k", TAVILY_URL=f"{api}/search", RATE_PER_MINUTE="1000", BOT_MODE="polling", SUPPORT_CONTACT="@devname", DEVELOPER="")

    bot = await start_bot(env)
    passed = []

    def ok(name):
        passed.append(name)
        print("PASS", name, flush=True)

    try:
        await expect(0, "", "setMyCommands")
        await push(message(text="/start"), "AI assistant"); ok("start + menu")
        await push(message(text="/developer"), "Developer: @devname"); ok("developer credit")
        await push(message(text="hi"), "<code>a&lt;b</code>", "editMessageText"); ok("streaming chat + HTML")
        await push(message(text="again"), "turns=3", "editMessageText"); ok("conversation memory")
        await push(message(text="/new"), "Fresh")
        await push(message(text="after reset"), "turns=1", "editMessageText"); ok("/new resets memory")
        await push(button("model:groq"), "Model set", "editMessageText")
        await push(message(text="fallback?"), "fallback?", "editMessageText"); ok("provider fallback")
        await push(button("model:claude"), "Model set", "editMessageText")
        await push(message(text="yo"), "CLAUDE-OK", "editMessageText"); ok("Claude adapter")
        await push(button("model:gemini"), "Model set", "editMessageText")
        await push(button("persona:coder"), "Coder", "editMessageText"); ok("persona buttons")
        photo = [{"file_id": "img", "file_unique_id": "i", "width": 1, "height": 1, "file_size": 70}]
        await push(message(photo=photo, caption="what is this"), "IMAGE-SEEN", "editMessageText"); ok("vision")
        voice = {"file_id": "aud", "file_unique_id": "a", "duration": 1, "mime_type": "audio/ogg", "file_size": 9}
        await push(message(voice=voice), "hello from voice", "editMessageText"); ok("voice note")
        doc = {"file_id": "doc", "file_unique_id": "d", "file_name": "plan.txt", "mime_type": "text/plain"}
        await push(message(document=doc), "Loaded plan.txt")
        await push(message(text="when do we launch?"), "DOC-SEEN", "editMessageText"); ok("document Q&A")
        await push(message(text="/cleardoc"), "removed")
        await push(message(text="/imagine a tiger"), "", "sendPhoto"); ok("image generation")
        await push(message(text="/search ai news"), "example.com/a", "editMessageText"); ok("web search + sources")
        await push(message(text=f"/summarize {api}/x"), "couldn't open"); ok("private-network URL blocked")
        await push(message(text="/translate hindi hello"), "Translate into hindi", "editMessageText"); ok("translate")
        await push(message(text="/export"), "", "sendDocument"); ok("export")
        await push(message(uid=200, text="/start ref_100"), "Invite applied"); ok("referrals")
        await push(message(chat=-500, text="@test_bot hello group"), "U100: hello group", "editMessageText")
        start = len(calls)
        queue.append({"update_id": next_id(), **message(chat=-500, text="not for the bot")})
        await asyncio.sleep(1)
        assert len(calls) == start, "bot answered an unaddressed group message"
        await push(message(chat=-500, text="/new"), "Only group admins"); ok("group behaviour")
        await push(message(text="/premium"), "XTR", "sendInvoice")
        query = {"id": "p", "from": user(100), "currency": "XTR", "total_amount": 150, "invoice_payload": "premium:30"}
        answered = await push({"pre_checkout_query": query}, "", "answerPreCheckoutQuery")
        assert answered["ok"] in ("true", "True"), answered
        payment = {"currency": "XTR", "total_amount": 150, "invoice_payload": "premium:30",
                   "telegram_payment_charge_id": "ch1", "provider_payment_charge_id": ""}
        await push(message(successful_payment=payment), "Premium active")
        await push(message(text="/usage"), "Premium"); ok("Telegram Stars premium")
        for _ in range(5):  # 25 free credits, 5 per image
            await push(message(uid=300, text="/imagine x"), "", "sendPhoto")
        await push(message(uid=300, text="/imagine x"), "Not enough credits"); ok("daily quota")
        await push(message(uid=1, text="/admin"), "Stars earned: 150"); ok("admin stats")
        made = await push(message(uid=1, text="/gencode 50"), "QS-", "sendMessage")
        code = re.search(r"QS-[A-Z0-9]{4}-[A-Z0-9]{4}", made["text"])[0]
        await push(message(uid=400, text=f"/redeem {code.lower()}"), "Your credits: 75")
        await push(message(uid=400, text=f"/redeem {code}"), "already used")
        await push(message(uid=401, text=f"/redeem {code}"), "fully used")
        await push(message(uid=401, text="/redeem QS-AAAA-AAAA"), "Invalid code")
        await push(message(uid=1, text="/codes"), "used 1/1")
        await push(message(uid=1, text=f"/delcode {code}"), "Code deleted")
        start = len(calls)
        queue.append({"update_id": next_id(), **message(uid=400, text="/gencode 999")})
        await asyncio.sleep(1)
        assert len(calls) == start, "a normal user made a code"
        ok("redeem codes")
        await push(message(uid=1, text="/gencode diwali50 50 2"), "DIWALI50", "sendMessage")
        await push(message(uid=1, text="/gencode DIWALI50 10"), "already exists")
        await push(message(uid=1, text="/gencode ab 5"), "4-32 letters")
        await push(message(uid=402, text="/redeem Diwali50"), "50 credits added")
        await push(message(uid=1, text="/delcode diwali50"), "Code deleted")
        await push(message(uid=1, text="/gencode DIWALI50 20"), "DIWALI50", "sendMessage")
        await push(message(uid=402, text="/redeem DIWALI50"), "Your credits: 95")
        ok("custom code names")
        await push(message(uid=402, text="hi"), "turns=", "editMessageText")
        await push(message(uid=402, text="/usage"), "Your credits: 94")
        await push(message(uid=1, text="/usage"), "unlimited")
        ok("credits show the real total")
        OUTSIDERS.add(500)
        await push(message(uid=500, text="hi"), "Join our channel first", "sendMessage")
        await push(message(uid=500, text="/start"), "Join our channel first", "sendMessage")
        await push(button("joined:check", uid=500), "have not joined", "answerCallbackQuery")
        OUTSIDERS.discard(500)
        await push(button("joined:check", uid=500), "All set", "sendMessage")
        await push(message(uid=500, text="hello now"), "hello now", "editMessageText")
        ok("force join")
        await push(message(uid=500, text="/channel"), "FREE DAILY CREDITS", "sendMessage"); ok("/channel command")
        start = len(calls)
        queue.append({"update_id": next_id(), **message(uid=501, text="let me in")})
        await expect(start, "Force join is not working", "sendMessage")
        await expect(start, "let me in", "editMessageText")
        ok("broken channel setup does not lock users out")
        await push(message(uid=1, text="/broadcast Hello all"), "Broadcast done")
        await push(message(uid=1, text="/refund 100 ch1"), "refunded"); ok("broadcast + refund")
        await push(message(uid=1, text="/ban 300"), "Banned")
        start = len(calls)
        queue.append({"update_id": next_id(), **message(uid=300, text="hi")})
        await asyncio.sleep(1)
        assert len(calls) == start, "banned user got a reply"
        ok("ban")
        await push(message(text="/remind 2s stretch"), "Reminder set")
        await expect(len(calls), "Reminder: stretch", "sendMessage", timeout=20); ok("reminders")
    finally:
        bot.terminate()
        await asyncio.wait_for(bot.wait(), 20)

    # webhook mode
    start = len(calls)
    bot = await start_bot(env | {"BOT_MODE": "webhook", "WEBHOOK_URL": f"http://127.0.0.1:{bot_port}",
                                 "PORT": str(bot_port), "WEBHOOK_SECRET": "s3cret",
                                 "GEMINI_MODEL": "bad", "GEMINI_FALLBACK_MODELS": "spare", "ANTHROPIC_API_KEY": ""})
    try:
        await expect(start, "", "setMyCommands")
        async with aiohttp.ClientSession() as http:
            url = f"http://127.0.0.1:{bot_port}"
            assert (await http.get(url + "/healthz")).status == 200
            update = {"update_id": next_id(), **message(text="/id")}
            assert (await http.post(url + "/telegram", json=update)).status == 403
            start = len(calls)
            headers = {"X-Telegram-Bot-Api-Secret-Token": "s3cret"}
            assert (await http.post(url + "/telegram", json=update, headers=headers)).status == 200
            await expect(start, "Your user ID", "sendMessage")
            start = len(calls)
            chat = {"update_id": next_id(), **message(text="spare please")}
            assert (await http.post(url + "/telegram", json=chat, headers=headers)).status == 200
            await expect(start, "spare please", "editMessageText")
            ok("spare Gemini model answers when the main one is down")
        ok("webhook mode + health check + secret")
    finally:
        bot.terminate()
        await asyncio.wait_for(bot.wait(), 20)
        await runner.cleanup()

    # units
    from formatting import split_text
    from web import fetch_page
    parts = split_text("```python\n" + "x = 1\n" * 2000 + "```")
    assert len(parts) > 1 and all(p.count("```") == 2 and len(p) < 4096 for p in parts)
    for bad in ("http://localhost/", "http://169.254.169.254/", "http://[::1]/", "http://2130706433/", "file:///etc/passwd"):
        try:
            await fetch_page(bad)
            raise AssertionError(f"{bad} was fetched")
        except (ValueError, OSError, aiohttp.ClientError):
            pass
    ok("message splitting + URL safety")
    print(f"\nALL {len(passed)} CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
