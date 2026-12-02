"""Миграция v5: индекс поставщиков для общего поиска по артикулам.

Идея: в индексе лежат ТОЛЬКО артикул, остатки по размерам, город и
необязательная цена. Фото, описания, себестоимость и заказы не покидают
базу владельца.
"""
from __future__ import annotations

import asyncio

from db.engine import open_db

DDL = """
CREATE TABLE IF NOT EXISTS supplier_index (
    id           INTEGER PRIMARY KEY,
    supplier_id  TEXT    NOT NULL,           -- код инстанса (PART-xxxx), не TG ID
    supplier_name TEXT   NOT NULL DEFAULT '',
    city         TEXT    NOT NULL DEFAULT '',
    sku          TEXT    NOT NULL,
    sizes        TEXT    NOT NULL DEFAULT '',-- '41:3,42:5' — только остатки
    total        INTEGER NOT NULL DEFAULT 0,
    price        REAL    NOT NULL DEFAULT 0, -- 0 = цена не публикуется
    updated_at   TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE(supplier_id, sku)
);
CREATE INDEX IF NOT EXISTS ix_index_sku ON supplier_index(sku);
CREATE INDEX IF NOT EXISTS ix_index_supplier ON supplier_index(supplier_id);

-- журнал обменов: кто, когда, сколько позиций
CREATE TABLE IF NOT EXISTS index_sync (
    id          INTEGER PRIMARY KEY,
    supplier_id TEXT    NOT NULL,
    supplier_name TEXT  NOT NULL DEFAULT '',
    sku_count   INTEGER NOT NULL DEFAULT 0,
    kind        TEXT    NOT NULL DEFAULT 'import',  -- import|export
    at          TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_sync_supplier ON index_sync(supplier_id, at);
"""

SETTINGS = [
    ("index_share_enabled", "0"),   # 1 = публиковать свои артикулы
    ("index_share_city", ""),       # город для индекса
    ("index_share_price", "0"),     # 1 = отдавать цену
    ("index_lookup_enabled", "1"),  # 1 = искать по индексу
]


async def run(db_path: str = "data/app.db") -> list[str]:
    conn = await open_db(db_path)
    done: list[str] = []
    try:
        await conn.executescript(DDL)
        done.append("supplier_index, index_sync")
        for key, value in SETTINGS:
            cur = await conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,))
            if await cur.fetchone() is None:
                await conn.execute("INSERT INTO settings(key, value) VALUES(?,?)", (key, value))
                done.append(key)
        await conn.commit()
    finally:
        await conn.close()
    return done


if __name__ == "__main__":
    print("added:", asyncio.run(run()) or "нет — схема актуальна")
