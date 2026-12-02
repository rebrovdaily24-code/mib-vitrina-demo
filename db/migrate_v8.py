"""Миграция v8: брендинг и базовые настройки магазина.

Зачем: продукт не должен быть зашит под кроссовки/один магазин. Название,
слоган, контакт менеджера и город по умолчанию хранятся в таблице settings
(она уже есть в schema.sql, читается через db.engine.get_setting) и
редактируются из админки без правки кода.

Скрипт только добивает отсутствующие ключи — существующие значения не
перетирает, поэтому запусков можно делать сколько угодно.

Запуск: ``python -m db.migrate_v8``
"""
from __future__ import annotations

import asyncio

from db.engine import get_setting, open_db, set_setting

# Ключ -> значение по умолчанию. Пустая строка = «не задан».
DEFAULTS: dict[str, str] = {
    "shop_name": "Ваш магазин",
    "shop_tagline": "Партнёрская CRM",
    "support_contact": "",
    "default_city": "",
}


async def run(db_path: str = "data/app.db") -> list[str]:
    """Добавить недостающие ключи. Возвращает список созданных ключей."""
    conn = await open_db(db_path)
    added: list[str] = []
    try:
        for key, value in DEFAULTS.items():
            if await get_setting(conn, key) is None:
                await set_setting(conn, key, value)
                added.append(key)
    finally:
        await conn.close()
    return added


if __name__ == "__main__":
    created = asyncio.run(run())
    print("added:", ", ".join(created) if created else "нет — настройки уже заданы")
