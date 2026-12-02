"""Миграция v21: уникальность SKU и номера заказа — в пределах магазина.

Зачем:
* До v21 уникальность ``products.sku`` и ``orders.number`` была глобальной:
  магазин #2 не мог завести SKU, уже занятый в магазине #1. Теперь
  ``db/repo`` фильтрует запросы по ``shop_id``, и уникальность считается в
  пределах магазина.
* ``schema.sql`` остаётся совместимым с базой без v18 (он не знает про
  ``shop_id``), поэтому составные индексы создаёт миграция, а не схема.

Что создаёт миграция:
* ``ux_products_shop_sku`` — ``UNIQUE (shop_id, sku) WHERE deleted_at IS NULL``
  (тот же частичный предикат, что у старого глобального индекса);
* ``ux_orders_shop_number`` — ``UNIQUE (shop_id, number)``.

Порядок шагов:
1. ``ensure_schema_in_place`` — шаги v18 на своём соединении. ``open_db``
   сюда не годится: полный ``schema.sql`` снова ставит глобальный
   ``ux_products_sku`` и падает на одинаковых SKU двух магазинов.
2. Удаление унаследованного ``ux_products_sku`` — ДО построения составного.
   Безусловный ``DROP INDEX IF EXISTS``: лишний раз безопасен, а порядок
   гарантирует, что глобальный индекс не переживёт миграцию.
3. Создание составных — ``IF NOT EXISTS``. Дубль внутри магазина даёт
   ``RuntimeError`` с подсказкой, а не «индекс не сошёлся».

``users.tg_id`` ОСТАЁТСЯ глобально уникальным (``UNIQUE`` в ``CREATE TABLE``):
один Telegram-аккаунт — один магазин. Иначе ``get_user(tg_id)`` без магазина
был бы неоднозначен; шаринг аккаунта между магазинами — отдельное продуктовое
решение, а не следствие изоляции каталога. ``repo.ensure_user`` на такую
попытку отвечает ``RepoError``.

Запуск: ``python -m db.migrate_v21``
"""
from __future__ import annotations

import asyncio

import aiosqlite

from db import migrate_v18
from db.engine import connect

# Унаследованные глобальные уникальные индексы — снимаются перед построением.
LEGACY_INDEXES = ("ux_products_sku",)

COMPOSITE = (
    (
        "products",
        "ux_products_shop_sku",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_products_shop_sku "
        "ON products(shop_id, sku) WHERE deleted_at IS NULL",
    ),
    (
        "orders",
        "ux_orders_shop_number",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_orders_shop_number "
        "ON orders(shop_id, number)",
    ),
)


async def _exists(conn: aiosqlite.Connection, kind: str, name: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Приводит уникальные индексы к v21. Пусто — всё уже актуально."""
    conn = await connect(db_path)
    done: list[str] = []
    try:
        await migrate_v18.ensure_schema_in_place(conn)
        for old in LEGACY_INDEXES:
            if await _exists(conn, "index", old):
                await conn.execute(f"DROP INDEX IF EXISTS {old}")
                done.append(f"drop-index:{old}")
        for table, name, ddl in COMPOSITE:
            if not await _exists(conn, "table", table) or await _exists(conn, "index", name):
                continue
            try:
                await conn.execute(ddl)
            except aiosqlite.IntegrityError as exc:
                raise RuntimeError(
                    f"Нельзя создать {name}: в {table} есть дубликаты в пределах "
                    "одного магазина (shop_id + ключ). Сведите дубли и повторите."
                ) from exc
            done.append(f"index:{name}")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("applied:", asyncio.run(run()) or "нет — индексы актуальны")
