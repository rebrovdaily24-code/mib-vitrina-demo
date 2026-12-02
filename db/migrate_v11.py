"""Миграция v11: бонусы партнёров, уровни лояльности и постинг в канал.

Зачем:
* партнёрам начисляются баллы за заказы (1 балл / 100 ₽). Журнал начислений и
  списаний — ``loyalty_log`` (идемпотентность по ``(order_id, reason)``),
  текущий баланс и уровень — ``loyalty_accounts`` (одна строка на user_id);
* товары можно публиковать в Telegram-канал. Чтобы один артикул не постился
  дважды, храним отметку ``channel_posts`` (product_id UNIQUE).

Идемпотентно: все таблицы — CREATE TABLE IF NOT EXISTS (+ индексы), повторный
запуск ничего не ломает. Колонки в существующие таблицы НЕ добавляются.

Запуск: ``python -m db.migrate_v11``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS loyalty_log (
    id       INTEGER PRIMARY KEY,
    user_id  INTEGER NOT NULL,
    delta    INTEGER NOT NULL,                    -- +начисление / -списание
    reason   TEXT    NOT NULL,                    -- order|redeem|manual|...
    order_id INTEGER NULL,                        -- заказ (если есть)
    at       TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_loyalty_log_order
    ON loyalty_log(order_id, reason);
CREATE INDEX IF NOT EXISTS ix_loyalty_log_user ON loyalty_log(user_id, at);

CREATE TABLE IF NOT EXISTS loyalty_accounts (
    user_id    INTEGER PRIMARY KEY,
    points     INTEGER NOT NULL DEFAULT 0,        -- накопленные баллы (всего)
    level      TEXT    NOT NULL DEFAULT 'bronze', -- bronze|silver|gold|platinum
    updated_at TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS channel_posts (
    product_id INTEGER PRIMARY KEY,               -- UNIQUE по артикулу товара
    posted_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
"""

TABLES = ("loyalty_log", "loyalty_accounts", "channel_posts")


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Создаёт недостающие таблицы. Возвращает список созданного."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for table in TABLES:
            if not await _has_table(conn, table):
                done.append(table)
        # executescript сам коммитит; CREATE ... IF NOT EXISTS безопасен
        await conn.executescript(DDL)
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
