"""Миграция v10: таймер резерва заказа.

Зачем: заказ держит резерв склада, пока партнёр его не подтвердит или не
отменит. Без дедлайна резерв «залипает» и товар недоступен другим. Поэтому:

- колонка ``orders.reserve_until`` (TEXT, ISO-8601 в UTC, как datetime('now'))
  — до какого момента резерв держится; NULL = без таймера;
- журнал ``reservation_log`` — кто и когда ставил/продлевал/снимал резерв,
  чтобы было видно автопродление и автоснятие по таймеру.

Идемпотентно: ALTER TABLE в SQLite не допускает повторного добавления, поэтому
колонку добавляем условно через PRAGMA table_info; таблица — IF NOT EXISTS.

Запуск: ``python -m db.migrate_v10``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

COLUMN = "reserve_until"
COLUMN_DDL = "ALTER TABLE orders ADD COLUMN reserve_until TEXT NULL"

LOG_DDL = """
CREATE TABLE IF NOT EXISTS reservation_log (
    id           INTEGER PRIMARY KEY,
    order_id     INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    action       TEXT    NOT NULL,                -- set|extend|release|expire
    minutes      INTEGER NOT NULL DEFAULT 0,       -- сколько ставили/продлевали
    reserve_until TEXT   NULL,                     -- новый дедлайн (если есть)
    actor_id     INTEGER NULL,                     -- кто выполнил (0 = система)
    note         TEXT    NOT NULL DEFAULT '',
    at           TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_reslog_order ON reservation_log(order_id, at);
CREATE INDEX IF NOT EXISTS ix_reslog_action ON reservation_log(action, at);
"""


async def _has_column(conn, table: str, column: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    return any(row["name"] == column for row in await cur.fetchall())


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        if not await _has_column(conn, "orders", COLUMN):
            await conn.execute(COLUMN_DDL)
            done.append(f"orders.{COLUMN}")
        if not await _has_table(conn, "reservation_log"):
            await conn.executescript(LOG_DDL)
            done.append("reservation_log")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
