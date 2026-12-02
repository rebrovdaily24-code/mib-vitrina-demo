"""Миграция v20: суперадмин сервиса (панель владельца SaaS).

Зачем:
* ``service_admins`` — список тех, кому открыта панель ``/sa``. Владелец
  (``settings.OWNER_ID``) всегда имеет доступ; остальные добавляются строкой
  ``tg_id`` + пометка ``note`` (кто такой). Таблица создаётся лениво при первом
  обращении к панели — старт бота её не требует.

Идемпотентно: CREATE ... IF NOT EXISTS и INSERT OR IGNORE, повторный запуск
ничего не ломает.

Запуск: ``python -m db.migrate_v20``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS service_admins (
    tg_id    INTEGER PRIMARY KEY,
    note     TEXT    NOT NULL DEFAULT '',
    added_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
"""

TABLES = ("service_admins",)


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db", owner_tg_id: int = 0) -> list[str]:
    """Создаёт ``service_admins`` и добавляет владельца. Возвращает изменения."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for table in TABLES:
            if not await _has_table(conn, table):
                done.append(table)
        await conn.executescript(DDL)
        await conn.commit()
        if owner_tg_id:
            cur = await conn.execute(
                "SELECT 1 FROM service_admins WHERE tg_id = ?", (int(owner_tg_id),)
            )
            if await cur.fetchone() is None:
                await conn.execute(
                    "INSERT OR IGNORE INTO service_admins(tg_id, note) VALUES(?, ?)",
                    (int(owner_tg_id), "owner"),
                )
                done.append(f"admin:{owner_tg_id}")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    import os

    print("added:", asyncio.run(run(owner_tg_id=int(os.getenv("OWNER_ID") or 0))) or "нет — схема актуальна")
