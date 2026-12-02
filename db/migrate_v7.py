"""Миграция v7: документы верификации — фото, видео, селфи.

Зачем: до v7 верификация хранила только один passport_file_id (фото на
развороте). Реальный флоу требует несколько шагов: фото документа,
видеокружок с документом и (опционально) селфи. Поэтому заводим отдельные
колонки под каждый артефакт, комментарий админа по решению и журнал
загруженных файлов verification_docs.

Идемпотентно: ALTER TABLE в SQLite колонку дважды не принимает, поэтому
каждую добавляем условно через PRAGMA table_info. Таблица создаётся
IF NOT EXISTS. Совместимость: старый passport_file_id остаётся и
дублирует photo для чтения другими модулями.

Запуск: python -m db.migrate_v7
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

# Колонка -> DDL (без имени колонки: его подставляем при ALTER).
COLS: dict[str, str] = {
    "passport_photo_id": "TEXT NOT NULL DEFAULT ''",   # фото документа
    "passport_video_id": "TEXT NOT NULL DEFAULT ''",   # видеокружок/видео с документом
    "passport_selfie_id": "TEXT NOT NULL DEFAULT ''",  # селфи с паспортом (опционально)
    "verification_note": "TEXT NOT NULL DEFAULT ''",   # комментарий админа
}

DOCS_DDL = """
CREATE TABLE IF NOT EXISTS verification_docs (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    kind       TEXT    NOT NULL,                -- photo|video|selfie
    file_id    TEXT    NOT NULL,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_vdocs_user ON verification_docs(user_id, kind);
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
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        for name, ddl in COLS.items():
            if not await _has_column(conn, "users", name):
                await conn.execute(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
                done.append(f"users.{name}")
        if not await _has_table(conn, "verification_docs"):
            await conn.executescript(DOCS_DDL)
            done.append("verification_docs")
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
