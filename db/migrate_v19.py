"""Миграция v19: тарифы магазина на подписку (5000/7500/9900 ₽ в месяц).

Зачем:
* Владелец теперь покупает подписку **своего** магазина, а не ключ для другого
  инстанса. Тарифы месячные: Старт / Бизнес / Максимум.
  ``days`` = длина периода (30 дней = 1 месяц).
* Годовые варианты (``m365*``) = 10 месяцев вместо 12 (скидка ~17%).
* ``orders_license.periods`` — на сколько месяцев покупается подписка
  (по умолчанию 1). Используется при подтверждении оплаты владельцем.

Идемпотентно: ``UPDATE ... WHERE code`` + ``INSERT OR IGNORE``. Повторный
запуск выставляет те же цены и не плодит дубли. Тарифы, не перечисленные
в ``SHOP_PLANS`` (старые m30/m90/m365), скрываются (``active = 0``), но
их история заказов сохраняется.

Зависит от v16 (``plans``, ``orders_license``). Запуск: ``python -m db.migrate_v19``
"""
from __future__ import annotations

import asyncio

from db import migrate_v16
from db.engine import open_db

# code, title, days, price, active
SHOP_PLANS = (
    ("start", "Старт", 30, 5000.0, 1),
    ("business", "Бизнес", 30, 7500.0, 1),
    ("max", "Максимум", 30, 9900.0, 1),
    # год = 10 месяцев (выгода 2 месяца)
    ("start_y", "Старт — год", 300, 50000.0, 1),
    ("business_y", "Бизнес — год", 300, 75000.0, 1),
    ("max_y", "Максимум — год", 300, 99000.0, 1),
)

SHOP_CODES = tuple(code for code, *_ in SHOP_PLANS)

# Старые тарифы v16, которые прячем из витрины подписки магазина.
LEGACY_CODES = ("m30", "m90", "m365")


async def _column_exists(conn, table: str, column: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    return any((row["name"] if isinstance(row, dict) or hasattr(row, "keys") else row[1])
               == column for row in await cur.fetchall())


async def run(db_path: str = "data/app.db") -> list[str]:
    """Обновляет тарифы магазина. Возвращает список изменений (пусто — уже было)."""
    # v16 — источник таблиц plans/orders_license. Запускаем идемпотентно,
    # чтобы миграция работала и на чистой БД.
    done: list[str] = list(await migrate_v16.run(db_path))
    conn = await open_db(db_path)
    try:
        for code, title, days, price, active in SHOP_PLANS:
            cur = await conn.execute(
                "UPDATE plans SET title = ?, days = ?, price = ?, active = ? WHERE code = ?",
                (title, days, price, active, code),
            )
            await conn.execute(
                "INSERT OR IGNORE INTO plans(code, title, days, price, active) "
                "VALUES(?,?,?,?,?)",
                (code, title, days, price, active),
            )
            if cur.rowcount == 0:
                done.append(f"plan:{code}")

        placeholders = ",".join("?" for _ in LEGACY_CODES)
        await conn.execute(
            f"UPDATE plans SET active = 0 WHERE code IN ({placeholders})", LEGACY_CODES,
        )

        if not await _column_exists(conn, "orders_license", "periods"):
            await conn.execute(
                "ALTER TABLE orders_license ADD COLUMN periods INTEGER NOT NULL DEFAULT 1"
            )
            done.append("orders_license.periods")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("updated:", asyncio.run(run()) or "нет — тарифы актуальны")
