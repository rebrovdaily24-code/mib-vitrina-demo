"""Миграция v6: Telegram file_id для фото товара.

Зачем: до v6 фото в каталоге жило только как sha256 файла из demo_photos
(колонка products.photo_sha). Загрузка фото из админки кладёт Telegram
file_id. Смешивать sha и file_id в одной колонке небезопасно, поэтому
заводим отдельную колонку photo_file_id — sha остаётся для демо-каталога.

Порядок чтения: сначала photo_file_id, затем photo_sha (реализовано в
routers/search.py и routers/photo_admin.py).
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

# ALTER TABLE в SQLite идемпотентности не даёт — колонку добавляем условно.
COLUMN = "photo_file_id"
COLUMN_DDL = "ALTER TABLE products ADD COLUMN photo_file_id TEXT NOT NULL DEFAULT ''"


async def _has_column(conn, table: str, column: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    return any(row["name"] == column for row in await cur.fetchall())


async def run(db_path: str = "data/app.db") -> list[str]:
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        if not await _has_column(conn, "products", COLUMN):
            await conn.execute(COLUMN_DDL)
            done.append(f"products.{COLUMN}")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
