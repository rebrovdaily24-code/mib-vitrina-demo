"""Миграция v15: состояние подписки инстанса (одна строка).

Зачем:
* ``license_state`` — авторитетный срок подписки для таймера. Ключ PB1-…
  подписан продавцом и пересобрать его нельзя, поэтому продление
  (накопление дней) хранится отдельно от ключа: ``until`` в строке — итоговый
  срок, ``key`` — последний принятый ключ для аудита.

Одна строка на инстанс: ``id INTEGER PRIMARY KEY CHECK(id = 1)``.

Идемпотентно: CREATE ... IF NOT EXISTS + INSERT OR IGNORE. Повторный запуск
ничего не ломает.

Запуск: ``python -m db.migrate_v15``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS license_state (
    id           INTEGER PRIMARY KEY CHECK(id = 1),
    key          TEXT    NOT NULL DEFAULT '',
    plan         TEXT    NOT NULL DEFAULT '',
    until        TEXT    NULL,
    activated_at TEXT    NULL,
    last_seen    TEXT    NULL
);
"""


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Создаёт license_state и строку состояния. Возвращает список сделанного."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        if not await _has_table(conn, "license_state"):
            done.append("license_state")
        await conn.executescript(DDL)
        cur = await conn.execute("SELECT 1 FROM license_state WHERE id = 1")
        if await cur.fetchone() is None:
            await conn.execute("INSERT OR IGNORE INTO license_state(id) VALUES(1)")
            done.append("license_state#1")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
