"""Миграция v18: базовая мультитенантность — несколько магазинов в одной базе.

Зачем:
* ``shops`` — реестр магазинов (тенантов). ``owner_tg_id`` — Telegram-владелец,
  уникален: один владелец = один магазин. ``plan``/``until`` — тариф и срок.
* Колонка ``shop_id INTEGER NOT NULL DEFAULT 1`` в ключевых таблицах. DEFAULT 1
  закрывает совместимость: старые INSERT без ``shop_id`` автоматически попадают
  в магазин #1, а существующие строки при ``ALTER TABLE`` получают 1.

По умолчанию заводим один магазин ``id=1`` с ``owner_tg_id=0`` — «магазин
инстанса». Приложение с одной базой продолжает работать без изменений.

Идемпотентно:
* ``CREATE TABLE IF NOT EXISTS`` + ``INSERT OR IGNORE`` (строка #1);
* колонки добавляются только если их нет (``PRAGMA table_info``);
* если таблицы из списка нет (база без ``schema.sql`` или без v13), создаётся
  пустая заглушка ``<table>(id INTEGER PRIMARY KEY)`` — только чтобы завести
  ``shop_id``. Реальную структуру дают ``schema.sql`` или миграция-владелец.

Спецтаблицы без ``shop_id`` по замыслу: ``settings`` (там ключ
``shop_id`` — «текущий» магазин), ``plans`` и ``license_state`` (глобальные
для инстанса).

Запуск: ``python -m db.migrate_v18``
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import aiosqlite

from db.engine import connect, init_schema

DEFAULT_SHOP_ID = 1

_SCHEMA_SQL = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")

DDL = """
CREATE TABLE IF NOT EXISTS shops (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL DEFAULT '',
    owner_tg_id INTEGER NOT NULL UNIQUE,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
    active      INTEGER NOT NULL DEFAULT 1,
    plan        TEXT    NOT NULL DEFAULT 'start',
    until       TEXT    NULL
);
"""

SHOP_TABLES = (
    "products", "product_sizes", "orders", "order_items", "users", "ledger",
    "withdrawals", "attachments", "stock_moves", "tickets", "reviews",
    "promo_codes", "supplier_index", "activity_log", "referral_codes", "referrals",
    # v21-дополнение: журнал событий заказа тоже пишется по магазину, иначе
    # порядковые INSERT с shop_id падают на базе, поднятой до v21.
    "order_events",
)

_COLUMN_SQL = "ALTER TABLE {table} ADD COLUMN shop_id INTEGER NOT NULL DEFAULT 1"


async def _has_table(conn: aiosqlite.Connection, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def _ensure_table(conn: aiosqlite.Connection, table: str) -> bool:
    """Создаёт пустую заглушку, если таблицы нет. True — создали.

    Заглушка ``(id INTEGER PRIMARY KEY)`` — минимум, чтобы добавить ``shop_id``
    и не упасть. Реальную структуру даёт ``schema.sql`` (``open_db``) или
    миграция-владелец (v12/v13/v9/v17). Живую таблицу не трогаем.
    """
    if await _has_table(conn, table):
        return False
    await conn.execute(f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY)")
    return True


async def _has_column(conn: aiosqlite.Connection, table: str, column: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    return any(row["name"] == column for row in await cur.fetchall())


async def _create_from_schema(conn: aiosqlite.Connection, table: str) -> bool:
    """CREATE TABLE IF NOT EXISTS копией ДДЛ из ``schema.sql``. True — выполнили."""
    found = re.findall(rf"CREATE TABLE IF NOT EXISTS {table}\s*\([^;]*\);", _SCHEMA_SQL)
    if not found:
        return False
    await conn.execute(found[0])
    return True


async def ensure_default_shop(
    conn: aiosqlite.Connection, shop_id: int = DEFAULT_SHOP_ID,
) -> bool:
    """Создаёт магазин инстанса, если реестр пуст. Возвращает True, если вставил.

    ``INSERT OR IGNORE`` без конфликта по ``owner_tg_id=0``: повторный запуск
    ничего не меняет (в т.ч. если владелец #1 уже перепривязан к реальному tg_id).
    """
    cur = await conn.execute("SELECT COUNT(*) AS n FROM shops")
    row = await cur.fetchone()
    if int(row["n"]) > 0:
        return False
    await conn.execute(
        "INSERT OR IGNORE INTO shops(id, name, owner_tg_id) VALUES(?, ?, 0)",
        (shop_id, "Магазин инстанса"),
    )
    return True


async def add_shop_id(conn: aiosqlite.Connection, table: str) -> bool:
    """Добавляет ``shop_id`` в таблицу, если колонки ещё нет. True — добавили."""
    if not await _has_table(conn, table):
        return False
    if await _has_column(conn, table, "shop_id"):
        return False
    await conn.execute(_COLUMN_SQL.format(table=table))
    return True


async def ensure_schema_in_place(conn: aiosqlite.Connection) -> None:
    """Шаги v18 на уже открытом соединении (без второго ``open_db``).

    Зачем: ``run`` открывает своё подключение; если вызывающий уже держит
    WAL-транзакцию, это даёт SQLITE_LOCKED. Здесь схема поднимается минимально
    и идемпотентно: ``shops``, магазин #1, ``shop_id`` во всех ``SHOP_TABLES``.
    Отсутствующие таблицы создаются копией ДДЛ из ``schema.sql``, а не пустой
    заглушкой ``(id INTEGER PRIMARY KEY)`` — заглушка затеняла бы настоящую
    таблицу. ``schema.sql`` целиком НЕ накатывается: глобальные уникальные
    индексы оттуда на живой базе с двумя магазинами уже не построятся.

    Ключ ``settings.shop_id`` НЕ ставится: текущий магазин выбирает вызывающий.
    """
    await conn.execute(DDL)
    await ensure_default_shop(conn)
    for table in SHOP_TABLES:
        if not await _has_table(conn, table) and not await _create_from_schema(conn, table):
            continue  # нет таблицы и нет её ДДЛ — создаст миграция-владелец
        await add_shop_id(conn, table)
    await conn.commit()


# Таблицы ``schema.sql``. По ним видно, достроена ли база: v18/v21 добавляют
# shop_id в таблицы, которые ``schema.sql`` уже создаёт. Если такая таблица есть
# без shop_id, ``run`` накатывает ``schema.sql`` (обычно — пустая/старая база).
SCHEMA_TABLES = (
    "product_sizes", "order_items", "users", "ledger",
    "withdrawals", "attachments", "stock_moves", "tickets",
)


async def schema_pending(conn: aiosqlite.Connection) -> bool:
    """True — есть таблица из ``schema.sql`` без ``shop_id`` (повторный init нужен)."""
    for table in SCHEMA_TABLES:
        if await _has_table(conn, table) and not await _has_column(conn, table, "shop_id"):
            return True
    return False


async def run(db_path: str = "data/app.db") -> list[str]:
    """Готовит базу к мультитенантности. Список изменений (пусто — актуально).

    Идемпотентно и безопасно для повторных запусков: ``schema.sql`` накатывается,
    только если база ещё не достроена v18 (есть таблица из ``schema.sql`` без
    ``shop_id``). Иначе ``CREATE UNIQUE INDEX ux_products_sku`` из ``schema.sql``
    упал бы на одинаковых SKU двух магазинов, а ``IF NOT EXISTS`` воскресил бы
    индекс, снятый v21.
    """
    conn = await connect(db_path)
    done: list[str] = []
    try:
        if await schema_pending(conn):
            await init_schema(conn)
            done.append("schema")
        if not await _has_table(conn, "shops"):
            done.append("shops")
        await conn.executescript(DDL)
        if await ensure_default_shop(conn):
            done.append("shop#1")
        for table in SHOP_TABLES:
            if not await _has_table(conn, table):
                if await _create_from_schema(conn, table):
                    done.append(table)
                else:
                    await _ensure_table(conn, table)
                    done.append(f"{table}(stub)")
            if await add_shop_id(conn, table):
                done.append(f"{table}.shop_id")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
