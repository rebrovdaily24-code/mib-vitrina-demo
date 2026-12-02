"""Миграция v17: реферальная программа на deep-links.

Зачем:
* ``referral_codes`` — короткий код приглашающего (лениво, при первом /ref).
  ``code`` уникален, ``user_id`` — внутренний id из ``users``.
* ``referrals`` — связь «кто кого привёл». ``invited_user_id`` уникален:
  один пользователь может быть приглашён только один раз (антифрод).
  ``status``: registered -> rewarded (бонус за первый заказ начислен один раз),
  ``bonus`` — фактически начисленная сумма, ``rewarded_at`` — когда.

Идемпотентно: CREATE ... IF NOT EXISTS, повторный запуск ничего не ломает
и не перезаписывает существующие строки.

Запуск: ``python -m db.migrate_v17``
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS referral_codes (
    user_id    INTEGER PRIMARY KEY,
    code       TEXT    NOT NULL UNIQUE,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_referral_codes_code ON referral_codes(code);

CREATE TABLE IF NOT EXISTS referrals (
    id              INTEGER PRIMARY KEY,
    inviter_user_id INTEGER NOT NULL,
    invited_user_id INTEGER NOT NULL UNIQUE,
    invited_tg_id   INTEGER NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'registered',
    bonus           REAL    NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    rewarded_at     TEXT    NULL
);
CREATE INDEX IF NOT EXISTS ix_referrals_inviter ON referrals(inviter_user_id, id);
CREATE INDEX IF NOT EXISTS ix_referrals_status ON referrals(status);
"""

TABLES = ("referral_codes", "referrals")


async def _has_table(conn, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def run(db_path: str = "data/app.db") -> list[str]:
    """Создаёт таблицы. Возвращает список добавленного (пусто — уже было)."""
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for table in TABLES:
            if not await _has_table(conn, table):
                done.append(table)
        await conn.executescript(DDL)
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
