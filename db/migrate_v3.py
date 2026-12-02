"""Миграция v3: таблица обращений к ассистенту."""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY,
    number     INTEGER NOT NULL UNIQUE,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    status     TEXT    NOT NULL DEFAULT 'open',
    body       TEXT    NOT NULL DEFAULT '',
    answer     TEXT    NOT NULL DEFAULT '',
    answered_by INTEGER NULL,
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    answered_at TEXT   NULL
);
CREATE INDEX IF NOT EXISTS ix_tickets_status ON tickets(status, created_at);
"""


async def run(db_path: str = "data/app.db") -> list[str]:
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        cur = await conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='tickets'"
        )
        if await cur.fetchone() is None:
            await conn.executescript(DDL)
            done.append("tickets")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
