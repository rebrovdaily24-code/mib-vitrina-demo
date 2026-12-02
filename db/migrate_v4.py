"""Миграция v4: верификация паспорта и работа без выкупа."""
from __future__ import annotations

import asyncio

from db.engine import open_db

COLS = {
    "verified": "INTEGER NOT NULL DEFAULT 0",
    "passport_file_id": "TEXT NOT NULL DEFAULT ''",
    "verification_status": "TEXT NOT NULL DEFAULT 'none'",
    "verified_at": "TEXT NULL",
    "no_buyout": "INTEGER NOT NULL DEFAULT 0",
}


async def run(db_path: str = "data/app.db") -> list[str]:
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        cur = await conn.execute("PRAGMA table_info(users)")
        have = {r[1] for r in await cur.fetchall()}
        for name, ddl in COLS.items():
            if name not in have:
                await conn.execute(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
                done.append(f"users.{name}")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
