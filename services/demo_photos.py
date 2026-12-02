"""Демо-обложки товаров: /demo_photos -> сессия прячет их в копию БД."""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from aiogram import Bot
from aiogram.types import FSInputFile

OUT = Path("demo_photos")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


async def upload_all(bot: Bot, db_path: str = "data/app.db") -> dict[str, str]:
    """Заливает SVG как документ-превью: Telegram не принимает SVG как photo.

    Возвращает {sku: file_id}.
    """
    from db.engine import open_db

    conn = await open_db(db_path)
    result: dict[str, str] = {}
    try:
        cur = await conn.execute(
            "SELECT sku, name, photo_sha FROM products WHERE photo_sha <> '' "
            "AND deleted_at IS NULL ORDER BY id"
        )
        for row in await cur.fetchall():
            path = OUT / f"{row['sku']}.svg"
            if not path.exists():
                continue
            msg = await bot.send_document(
                # в личный чат владельца, чтобы file_id жил долго
                (await bot.me()).id,
                FSInputFile(path, filename=f"{row['sku']}.svg"),
                disable_notification=True,
            )
            if msg.document:
                result[row["sku"]] = msg.document.file_id
        return result
    finally:
        await conn.close()


async def verify(db_path: str = "data/app.db") -> tuple[int, int]:
    """Сверяет фото-обложки на диске с каталогом: (есть, всего)."""
    from db.engine import open_db

    conn = await open_db(db_path)
    try:
        cur = await conn.execute(
            "SELECT sku, photo_sha FROM products WHERE deleted_at IS NULL AND photo_sha <> ''"
        )
        rows = await cur.fetchall()
        have = 0
        for r in rows:
            path = OUT / f"{r['sku']}.svg"
            if path.exists() and digest(path) == r["photo_sha"]:
                have += 1
        return have, len(rows)
    finally:
        await conn.close()


if __name__ == "__main__":
    print(asyncio.run(verify()))
