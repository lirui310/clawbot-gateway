"""SQLite 持久化层 —— sessions + messages"""
import os
import time
from pathlib import Path
from typing import Optional

import aiosqlite

DATA_DIR = Path(__file__).parent / "data"
DB_PATH  = DATA_DIR / "sessions.db"


async def init_db():
    DATA_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id            TEXT PRIMARY KEY,
                bot_token     TEXT NOT NULL,
                baseurl       TEXT NOT NULL,
                from_user_id  TEXT NOT NULL DEFAULT '',
                context_token TEXT NOT NULL DEFAULT '',
                created_at    REAL NOT NULL,
                last_active   REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                from_uid    TEXT NOT NULL,
                content     TEXT NOT NULL,
                ts          REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_msg_session
                ON messages(session_id, ts DESC);
        """)
        await db.commit()


async def save_session(session_id: str, bot_token: str, baseurl: str):
    now = time.time()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT OR REPLACE INTO sessions
               (id, bot_token, baseurl, created_at, last_active)
               VALUES (?,?,?,?,?)""",
            (session_id, bot_token, baseurl, now, now),
        )
        await db.commit()


async def update_session(session_id: str, from_user_id: str, context_token: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """UPDATE sessions
               SET from_user_id=?, context_token=?, last_active=?
               WHERE id=?""",
            (from_user_id, context_token, time.time(), session_id),
        )
        await db.commit()


async def get_session(session_id: str) -> Optional[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_all_sessions() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM sessions ORDER BY last_active DESC") as cur:
            return [dict(r) for r in await cur.fetchall()]


async def delete_session(session_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
        await db.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
        await db.commit()


async def add_message(session_id: str, from_uid: str, content: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO messages(session_id, from_uid, content, ts) VALUES (?,?,?,?)",
            (session_id, from_uid, content, time.time()),
        )
        await db.commit()


async def get_messages(session_id: str, limit: int = 50) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """SELECT from_uid, content, ts FROM messages
               WHERE session_id=? ORDER BY ts DESC LIMIT ?""",
            (session_id, limit),
        ) as cur:
            rows = await cur.fetchall()
    return [{"from": r["from_uid"], "text": r["content"], "ts": r["ts"]} for r in rows]
