"""Миграция v13: отзывы на товары.

Зачем:
* ``reviews`` — оценки покупателей/партнёров по товару (1..5 звёзд + текст);
  ``user_id`` — внутренний id пользователя, ``tg_id`` — Telegram id для быстрых
  выборок; ``UNIQUE(user_id, product_id)`` — один отзыв на товар от человека
  (повторная оценка обновляет существующую строку, см. services/reviews.py).

Идемпотентно: CREATE ... IF NOT EXISTS, повторный запуск ничего не ломает.

Запуск: ``python -m db.migrate_v13``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS reviews (
    id         INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL,
    tg_id      INTEGER NOT NULL DEFAULT 0,
    rating     INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    text       TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, product_id)
);
CREATE INDEX IF NOT EXISTS ix_reviews_product ON reviews(product_id, created_at);
"""

TABLES = ("reviews",)


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Создаёт недостающие таблицы. Возвращает список реально добавленных."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for table in TABLES:
            if not await _has_table(conn, table):
                done.append(table)
        await conn.executescript(DDL)
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
