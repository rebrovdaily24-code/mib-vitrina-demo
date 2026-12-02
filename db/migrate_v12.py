"""Миграция v12: журнал активности и фича-флаги для владельческой панели.

Зачем:
* ``activity_log`` — лента событий владельческой админки (кто, что, когда).
  ``user_id`` — внутренний id пользователя (может быть NULL для системных),
  ``tg_id`` — Telegram id для быстрого поиска;
* ``feature_flags`` — глобальные переключатели функций (catalog, order, ...);
* ``user_flags`` — персональные переключатели (пользователь × флаг).

Идемпотентно: все таблицы — CREATE ... IF NOT EXISTS, дефолтные флаги —
INSERT OR IGNORE. Повторный запуск ничего не ломает.

Запуск: ``python -m db.migrate_v12``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS activity_log (
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NULL,                          -- внутренний id (NULL для системных)
    tg_id   INTEGER NULL,                          -- telegram id
    kind    TEXT    NOT NULL,                      -- menu|panel|users|card|flag|block|...
    detail  TEXT    NOT NULL DEFAULT '',
    at      TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_activity_log_at   ON activity_log(at);
CREATE INDEX IF NOT EXISTS ix_activity_log_user ON activity_log(user_id, at);

CREATE TABLE IF NOT EXISTS feature_flags (
    key     TEXT    PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    note    TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS user_flags (
    user_id INTEGER NOT NULL,
    flag    TEXT    NOT NULL,
    PRIMARY KEY (user_id, flag)
);
"""

TABLES = ("activity_log", "feature_flags", "user_flags")

DEFAULT_FLAGS = ("catalog", "order", "index", "payouts", "verify", "promote")


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Создаёт недостающие таблицы и вставляет дефолтные флаги.

    Возвращает список того, что реально добавилось (таблицы + новые флаги).
    """
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for table in TABLES:
            if not await _has_table(conn, table):
                done.append(table)
        # executescript сам коммитит; IF NOT EXISTS безопасен
        await conn.executescript(DDL)
        await conn.commit()
        # Дефолтные флаги: добавляем только отсутствующие (idempotent).
        for key in DEFAULT_FLAGS:
            cur = await conn.execute("SELECT 1 FROM feature_flags WHERE key = ?", (key,))
            if await cur.fetchone() is None:
                await conn.execute(
                    "INSERT OR IGNORE INTO feature_flags(key, enabled, note) VALUES(?, 1, '')",
                    (key,),
                )
                done.append(f"flag:{key}")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
