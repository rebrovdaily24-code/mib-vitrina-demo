"""Миграция v9: промокоды и параметры доставки в заказе.

Зачем:
* скидки раньше не хранились — цену заказа считали «в лоб». Заводим
  promo_codes (каталог кодов) и promo_uses (журнал применений к заказам),
  а в orders — снапшот применённого кода и итоговой скидки;
* доставку выбирал партнёр, но она нигде не фиксировалась. Добавляем в
  orders delivery_method (pвз|courier|post|pickup) и delivery_cost
  (стоимость на момент заказа).

Идемпотентно: таблицы — IF NOT EXISTS, колонки — через PRAGMA table_info
(SQLite не даёт ALTER ... IF NOT EXISTS). Повторный запуск ничего не ломает.

Запуск: ``python -m db.migrate_v9``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

# Колонка -> тип/ограничение. Имя подставляем при ALTER.
ORDER_COLS: dict[str, str] = {
    "promo_code": "TEXT NOT NULL DEFAULT ''",     # применённый промокод (снапшот)
    "discount": "REAL NOT NULL DEFAULT 0",        # скидка по промокоду
    "delivery_method": "TEXT NOT NULL DEFAULT ''",  # pвз|courier|post|pickup
    "delivery_cost": "REAL NOT NULL DEFAULT 0",   # стоимость доставки
}

PROMO_DDL = """
CREATE TABLE IF NOT EXISTS promo_codes (
    id         INTEGER PRIMARY KEY,
    code       TEXT    NOT NULL UNIQUE,          -- хранится в UPPER
    kind       TEXT    NOT NULL CHECK (kind IN ('percent', 'fixed')),
    value      REAL    NOT NULL,                 -- % (1..100) или рубли
    min_total  REAL    NOT NULL DEFAULT 0,       -- порог суммы заказа
    max_uses   INTEGER NOT NULL DEFAULT 0,       -- 0 = без лимита
    used       INTEGER NOT NULL DEFAULT 0,
    active     INTEGER NOT NULL DEFAULT 1,
    expires_at TEXT    NULL,                     -- 'YYYY-MM-DD[ HH:MM:SS]' (UTC)
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_promo_code ON promo_codes(code);

CREATE TABLE IF NOT EXISTS promo_uses (
    id         INTEGER PRIMARY KEY,
    promo_id   INTEGER NOT NULL REFERENCES promo_codes(id),
    order_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    amount     REAL    NOT NULL DEFAULT 0,       -- сумма скидки
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_promo_uses_promo ON promo_uses(promo_id, created_at);
CREATE INDEX IF NOT EXISTS ix_promo_uses_order ON promo_uses(order_id);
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
    """Добавляет таблицы/колонки, если их нет. Возвращает список сделанного."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for name, ddl in ORDER_COLS.items():
            if not await _has_column(conn, "orders", name):
                await conn.execute(f"ALTER TABLE orders ADD COLUMN {name} {ddl}")
                done.append(f"orders.{name}")
        for table in ("promo_codes", "promo_uses"):
            if not await _has_table(conn, table):
                done.append(table)
        # executescript сам коммитит; CREATE ... IF NOT EXISTS безопасен
        await conn.executescript(PROMO_DDL)
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
