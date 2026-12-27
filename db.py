"""Storage: SQLite by default, PostgreSQL (Supabase, Neon, Render) when DATABASE_URL is set."""
import re
import time
from datetime import datetime
from pathlib import Path

import aiosqlite

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id BIGINT PRIMARY KEY, username TEXT, name TEXT, created BIGINT,
        provider TEXT DEFAULT '', voice INTEGER DEFAULT 0, premium_until BIGINT DEFAULT 0,
        bonus INTEGER DEFAULT 0, banned INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0,
        used_day TEXT DEFAULT '', used INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS chats (
        id BIGINT PRIMARY KEY, persona TEXT DEFAULT 'assistant', custom_prompt TEXT DEFAULT '',
        doc_name TEXT DEFAULT '', doc_text TEXT DEFAULT '')""",
    "CREATE TABLE IF NOT EXISTS messages (id {pk}, chat_id BIGINT, role TEXT, content TEXT, created BIGINT)",
    "CREATE INDEX IF NOT EXISTS messages_chat ON messages (chat_id, id)",
    "CREATE TABLE IF NOT EXISTS reminders (id {pk}, chat_id BIGINT, user_id BIGINT, due BIGINT, text TEXT)",
    """CREATE TABLE IF NOT EXISTS payments (
        charge_id TEXT PRIMARY KEY, user_id BIGINT, stars INTEGER, created BIGINT, refunded INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS codes (
        code TEXT PRIMARY KEY, credits INTEGER, max_uses INTEGER, used INTEGER DEFAULT 0, created BIGINT)""",
    """CREATE TABLE IF NOT EXISTS redemptions (
        code TEXT, user_id BIGINT, created BIGINT, PRIMARY KEY (code, user_id))""",
]
KEEP_MESSAGES = 200


class Database:
    def __init__(self, url: str, sqlite_path: str, tz):
        self.url, self.sqlite_path, self.tz = url, sqlite_path, tz
        self.pool = self.conn = None

    async def connect(self):
        if self.url:
            import asyncpg
            # statement_cache_size=0 keeps connection poolers (PgBouncer, Supavisor) happy
            self.pool = await asyncpg.create_pool(self.url, min_size=1, max_size=5, statement_cache_size=0)
            pk = "BIGSERIAL PRIMARY KEY"
        else:
            Path(self.sqlite_path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = await aiosqlite.connect(self.sqlite_path, isolation_level=None)
            self.conn.row_factory = aiosqlite.Row
            await self.conn.execute("PRAGMA journal_mode=WAL")
            pk = "INTEGER PRIMARY KEY AUTOINCREMENT"
        for statement in SCHEMA:
            await self.execute(statement.format(pk=pk))

    async def close(self):
        if self.pool:
            await self.pool.close()
        if self.conn:
            await self.conn.close()

    @staticmethod
    def _pg(sql: str) -> str:
        count = iter(range(1, 100))
        return re.sub(r"\?", lambda _: f"${next(count)}", sql)

    async def execute(self, sql: str, *args) -> int:
        """Run a statement and return the number of affected rows."""
        if self.pool:
            tail = (await self.pool.execute(self._pg(sql), *args)).split()[-1]
            return int(tail) if tail.isdigit() else 0
        async with self.conn.execute(sql, args) as cursor:
            return cursor.rowcount

    async def fetch(self, sql: str, *args) -> list[dict]:
        if self.pool:
            return [dict(r) for r in await self.pool.fetch(self._pg(sql), *args)]
        async with self.conn.execute(sql, args) as cursor:
            return [dict(r) for r in await cursor.fetchall()]

    async def one(self, sql: str, *args) -> dict | None:
        rows = await self.fetch(sql, *args)
        return rows[0] if rows else None

    # ---- users and chats ----
    async def ensure_user(self, uid: int, username: str | None, name: str) -> dict:
        is_new = await self.execute(
            "INSERT INTO users (id, username, name, created) VALUES (?,?,?,?) ON CONFLICT (id) DO NOTHING",
            uid, username or "", name, int(time.time())) == 1
        if not is_new:
            await self.execute("UPDATE users SET username=?, name=?, blocked=0 WHERE id=?",
                               username or "", name, uid)
        user = await self.user(uid)
        user["is_new"] = is_new
        return user

    async def user(self, uid: int) -> dict | None:
        return await self.one("SELECT * FROM users WHERE id=?", uid)

    async def set_user(self, uid: int, **fields):
        sets = ", ".join(f"{k}=?" for k in fields)  # keys come from code, never from users
        return await self.execute(f"UPDATE users SET {sets} WHERE id=?", *fields.values(), uid)

    async def chat(self, cid: int) -> dict:
        await self.execute("INSERT INTO chats (id) VALUES (?) ON CONFLICT (id) DO NOTHING", cid)
        return await self.one("SELECT * FROM chats WHERE id=?", cid)

    async def set_chat(self, cid: int, **fields):
        await self.chat(cid)
        sets = ", ".join(f"{k}=?" for k in fields)
        await self.execute(f"UPDATE chats SET {sets} WHERE id=?", *fields.values(), cid)

    # ---- history ----
    async def add_message(self, cid: int, role: str, content: str):
        await self.execute("INSERT INTO messages (chat_id, role, content, created) VALUES (?,?,?,?)",
                           cid, role, content, int(time.time()))
        await self.execute(
            "DELETE FROM messages WHERE chat_id=? AND id <= COALESCE("
            "(SELECT id FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?), 0)",
            cid, cid, KEEP_MESSAGES)

    async def history(self, cid: int, limit: int) -> list[dict]:
        rows = await self.fetch(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?", cid, limit)
        return rows[::-1]

    async def clear_history(self, cid: int):
        await self.execute("DELETE FROM messages WHERE chat_id=?", cid)

    # ---- quota and premium ----
    def today(self) -> str:
        return datetime.now(self.tz).strftime("%Y-%m-%d")

    async def _roll_day(self, uid: int):
        today = self.today()
        await self.execute("UPDATE users SET used_day=?, used=0 WHERE id=? AND used_day<>?", today, uid, today)

    async def consume(self, uid: int, limit: int, cost: int) -> str | None:
        """Atomically take `cost` credits: daily allowance first, then bonus credits."""
        await self._roll_day(uid)
        if await self.execute("UPDATE users SET used=used+? WHERE id=? AND used+?<=?", cost, uid, cost, limit):
            return "used"
        if await self.execute("UPDATE users SET bonus=bonus-? WHERE id=? AND bonus>=?", cost, uid, cost):
            return "bonus"
        return None

    async def refund(self, uid: int, source: str, cost: int):
        if source == "used":
            await self.execute("UPDATE users SET used=used-? WHERE id=? AND used>=?", cost, uid, cost)
        elif source == "bonus":
            await self.execute("UPDATE users SET bonus=bonus+? WHERE id=?", cost, uid)

    async def remaining(self, uid: int, limit: int) -> tuple[int, int]:
        await self._roll_day(uid)
        user = await self.user(uid)
        return max(0, limit - user["used"]), user["bonus"]

    async def add_premium(self, uid: int, days: int) -> int:
        user = await self.user(uid)
        until = max(int(time.time()), user["premium_until"]) + days * 86400
        await self.set_user(uid, premium_until=until)
        return until

    async def record_payment(self, charge_id: str, uid: int, stars: int) -> bool:
        return await self.execute(
            "INSERT INTO payments (charge_id, user_id, stars, created) VALUES (?,?,?,?) "
            "ON CONFLICT (charge_id) DO NOTHING", charge_id, uid, stars, int(time.time())) == 1

    # ---- redeem codes ----
    async def add_code(self, code: str, credits: int, uses: int) -> bool:
        """False if that code already exists."""
        return await self.execute("INSERT INTO codes (code, credits, max_uses, created) VALUES (?,?,?,?) "
                                  "ON CONFLICT (code) DO NOTHING", code, credits, uses, int(time.time())) == 1

    async def redeem(self, code: str, uid: int) -> int | str:
        """Return the credits added, or why not: 'invalid', 'already' or 'finished'."""
        row = await self.one("SELECT credits FROM codes WHERE code=?", code)
        if not row:
            return "invalid"
        # the primary key stops one user using a code twice, even with parallel messages
        if not await self.execute("INSERT INTO redemptions (code, user_id, created) VALUES (?,?,?) "
                                  "ON CONFLICT (code, user_id) DO NOTHING", code, uid, int(time.time())):
            return "already"
        if not await self.execute("UPDATE codes SET used=used+1 WHERE code=? AND used<max_uses", code):
            await self.execute("DELETE FROM redemptions WHERE code=? AND user_id=?", code, uid)
            return "finished"
        await self.execute("UPDATE users SET bonus=bonus+? WHERE id=?", row["credits"], uid)
        return row["credits"]

    # ---- reminders ----
    async def add_reminder(self, cid: int, uid: int, due: int, text: str):
        await self.execute("INSERT INTO reminders (chat_id, user_id, due, text) VALUES (?,?,?,?)",
                           cid, uid, due, text)

    async def reminders(self, uid: int) -> list[dict]:
        return await self.fetch("SELECT * FROM reminders WHERE user_id=? ORDER BY due", uid)

    async def due_reminders(self) -> list[dict]:
        return await self.fetch("SELECT * FROM reminders WHERE due<=? ORDER BY due LIMIT 50", int(time.time()))

    async def stats(self) -> dict:
        async def count(sql, *args):
            return (await self.one(sql, *args))["n"]
        return {
            "Users": await count("SELECT COUNT(*) AS n FROM users"),
            "Active today": await count("SELECT COUNT(*) AS n FROM users WHERE used_day=?", self.today()),
            "Premium": await count("SELECT COUNT(*) AS n FROM users WHERE premium_until>?", int(time.time())),
            "Stored messages": await count("SELECT COUNT(*) AS n FROM messages"),
            "Pending reminders": await count("SELECT COUNT(*) AS n FROM reminders"),
            "Stars earned": await count("SELECT COALESCE(SUM(stars),0) AS n FROM payments WHERE refunded=0"),
        }
