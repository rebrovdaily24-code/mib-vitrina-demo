"""Идемпотентная миграция: category/photo_sha для products + демо-таблица."""
from __future__ import annotations

import asyncio

from db.engine import open_db

COLS = {"category": "TEXT NOT NULL DEFAULT ''", "photo_sha": "TEXT NOT NULL DEFAULT ''"}


async def run(db_path: str = "data/app.db") -> list[str]:
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        cur = await conn.execute("PRAGMA table_info(products)")
        have = {r[1] for r in await cur.fetchall()}
        for name, ddl in COLS.items():
            if name not in have:
                await conn.execute(f"ALTER TABLE products ADD COLUMN {name} {ddl}")
                done.append(name)
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
