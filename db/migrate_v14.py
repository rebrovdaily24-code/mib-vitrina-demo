"""Миграция v14: отметка времени оплаты заказа.

Зачем:
* ``orders.paid_at`` — когда заказ оплачен (для отчётов и уведомлений).
  Колонка заполняется при переходе ``payment_status`` в ``paid``;
  для старых оплаченных заказов оставляем NULL.
* ``cart_pings`` (брошенная корзина) здесь НЕ создаётся — services.cart_reminder
  делает это лениво; индексы не нужны (PRIMARY KEY по user_id).

Идемпотентно: колонка добавляется условно через PRAGMA table_info
(ALTER TABLE в SQLite не терпит повторов).

Запуск: ``python -m db.migrate_v14``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

COLUMNS = (("paid_at", "TEXT NULL"),)


async def _has_column(conn, table: str, column: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    return any(row["name"] == column for row in await cur.fetchall())


async def run(db_path: str = "data/app.db") -> list[str]:
    """Добавляет недостающие колонки в orders. Возвращает список добавленного."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for name, ddl in COLUMNS:
            if not await _has_column(conn, "orders", name):
                await conn.execute(f"ALTER TABLE orders ADD COLUMN {name} {ddl}")
                done.append(f"orders.{name}")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
