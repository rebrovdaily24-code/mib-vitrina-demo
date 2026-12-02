"""Миграция v16: витрина подписки — тарифы и заказы на лицензию.

Зачем:
* ``plans`` — тарифы подписки, которые видит покупатель в разделе «Купить».
  ``code`` уникален (m30/m90/m365), ``days`` — срок ключа, ``price`` — цена в
  рублях, ``active=0`` скрывает тариф из витрины, не удаляя историю заказов.
* ``orders_license`` — заявки на покупку подписки. ``status``:
  pending -> waiting_confirm -> paid (или cancelled). ``key_issued`` хранит
  выданный ключ PB1-… для аудита, ``paid_at`` заполняется при подтверждении.

Идемпотентно: CREATE ... IF NOT EXISTS + INSERT OR IGNORE. Повторный запуск
ничего не ломает и не перезаписывает уже изменённые тарифы.

Запуск: ``python -m db.migrate_v16``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS plans (
    id     INTEGER PRIMARY KEY,
    code   TEXT    NOT NULL UNIQUE,
    title  TEXT    NOT NULL,
    days   INTEGER NOT NULL,
    price  REAL    NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS orders_license (
    id         INTEGER PRIMARY KEY,
    tg_id      INTEGER NOT NULL,
    plan_code  TEXT    NOT NULL,
    amount     REAL    NOT NULL DEFAULT 0,
    status     TEXT    NOT NULL DEFAULT 'pending',
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    paid_at    TEXT    NULL,
    key_issued TEXT    NOT NULL DEFAULT '',
    note       TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_orders_license_tg ON orders_license(tg_id, id);
CREATE INDEX IF NOT EXISTS ix_orders_license_status ON orders_license(status, id);
"""

# code, title, days, price
DEFAULT_PLANS = (
    ("m30", "30 дней", 30, 990.0),
    ("m90", "90 дней", 90, 2490.0),
    ("m365", "365 дней", 365, 7900.0),
)

TABLES = ("plans", "orders_license")


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Создаёт таблицы и сеет тарифы. Возвращает список сделанного."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for table in TABLES:
            if not await _has_table(conn, table):
                done.append(table)
        await conn.executescript(DDL)
        for code, title, days, price in DEFAULT_PLANS:
            await conn.execute(
                "INSERT OR IGNORE INTO plans(code, title, days, price, active) "
                "VALUES(?,?,?,?,1)",
                (code, title, days, price),
            )
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
