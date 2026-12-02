"""Миграция v22: тарифные лимиты магазина (клиентский инстанс как хаб).

Зачем:
* Хаб раздаёт клиентам **копии** бота: клиент вводит ключ -> у него появляется
  свой магазин (``shops``) с набором функций **по тарифу**.
* Лимиты и набор модулей храним в базе, а не в коде: их можно менять без
  релиза. Ключ даёт только ``plan`` — конкретные числа читаются из
  ``plan_limits``.

Что делает миграция:
1. ``shops`` получает колонки ``plan_code``, ``seats``, ``items_limit``,
   ``orders_limit``, ``limit_period`` — каждая добавляется, только если её нет
   (``PRAGMA table_info``), поэтому повторный запуск ничего не меняет.
2. ``plan_limits(code PK, seats, items_limit, orders_limit, features)`` —
   заполняется ``INSERT OR IGNORE`` (существующие правки не затираются).

Значения по умолчанию: ``start`` = 30/1000/300, ``business`` = 150/10000/2000,
``max`` = без лимита (``-1``).

Идемпотентно. Запуск: ``python -m db.migrate_v22``
"""
from __future__ import annotations

import asyncio

import aiosqlite

from db import migrate_v18
from db.engine import connect

# Колонка -> SQL-фрагмент добавления (DEFAULT подставляет значение старым строкам).
SHOP_COLUMNS = {
    "plan_code": "plan_code TEXT NOT NULL DEFAULT 'start'",
    "seats": "seats INTEGER NOT NULL DEFAULT 30",
    "items_limit": "items_limit INTEGER NOT NULL DEFAULT 1000",
    "orders_limit": "orders_limit INTEGER NOT NULL DEFAULT 300",
    "limit_period": "limit_period TEXT NOT NULL DEFAULT 'month'",
}

PLAN_LIMITS_DDL = """
CREATE TABLE IF NOT EXISTS plan_limits (
    code         TEXT    PRIMARY KEY,
    seats        INTEGER NOT NULL DEFAULT -1,
    items_limit  INTEGER NOT NULL DEFAULT -1,
    orders_limit INTEGER NOT NULL DEFAULT -1,
    features     TEXT    NOT NULL DEFAULT ''
);
"""

# code -> (seats, items_limit, orders_limit). -1 = без лимита.
PLAN_LIMITS: dict[str, tuple[int, int, int]] = {
    "start": (30, 1000, 300),
    "business": (150, 10000, 2000),
    "max": (-1, -1, -1),
}


async def _has_column(conn: aiosqlite.Connection, table: str, column: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    return any(row["name"] == column for row in await cur.fetchall())


async def ensure_schema_in_place(conn: aiosqlite.Connection) -> list[str]:
    """Шаги v22 на уже открытом соединении. Возвращает список изменений.

    ``shops`` поднимается шагами v18, если её ещё нет (база без реестра).
    """
    await migrate_v18.ensure_schema_in_place(conn)
    done: list[str] = []
    for column, ddl in SHOP_COLUMNS.items():
        if await _has_column(conn, "shops", column):
            continue
        await conn.execute(f"ALTER TABLE shops ADD COLUMN {ddl}")
        done.append(f"shops.{column}")
    await conn.execute(PLAN_LIMITS_DDL)
    for code, (seats, items, orders) in PLAN_LIMITS.items():
        cur = await conn.execute(
            "INSERT OR IGNORE INTO plan_limits(code, seats, items_limit, orders_limit) "
            "VALUES(?,?,?,?)",
            (code, seats, items, orders),
        )
        if cur.rowcount:
            done.append(f"plan_limits:{code}")
    await conn.commit()
    return done


async def run(db_path: str = "data/app.db") -> list[str]:
    """Приводит базу к v22. Пусто — всё уже актуально."""
    conn = await connect(db_path)
    try:
        return await ensure_schema_in_place(conn)
    finally:
        await conn.close()


if __name__ == "__main__":
    print("applied:", asyncio.run(run()) or "нет — схема актуальна")
