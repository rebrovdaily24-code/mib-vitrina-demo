"""Подключение к SQLite, схема, транзакции, бэкап."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


async def connect(db_path: str) -> aiosqlite.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(db_path)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA foreign_keys=ON")
    await conn.execute("PRAGMA busy_timeout=5000")
    return conn


async def init_schema(conn: aiosqlite.Connection) -> None:
    await conn.execute("PRAGMA foreign_keys=OFF")
    await conn.executescript(_SCHEMA_PATH.read_text(encoding="utf-8"))
    await conn.commit()
    await conn.execute("PRAGMA foreign_keys=ON")


async def open_db(db_path: str) -> aiosqlite.Connection:
    conn = await connect(db_path)
    await init_schema(conn)
    return conn


# Одно соединение на процесс: запись сериализуем, чтобы не ловить LOCKED
# на партнёрских сценариях (резерв склада + списание + начисление).
_write_lock = asyncio.Lock()


@asynccontextmanager
async def transaction(conn: aiosqlite.Connection) -> AsyncIterator[aiosqlite.Connection]:
    # Вложенный вызов: соединение уже в транзакции — не открываем новую,
    # не коммитим/откатываем чужую и НЕ берём _write_lock повторно
    # (внутри внешнего блока она уже удерживается и не реентерабельна).
    if getattr(conn, "in_transaction", False):
        yield conn
        return
    await _write_lock.acquire()
    try:
        await conn.execute("BEGIN IMMEDIATE")
        yield conn
    except Exception:
        await conn.rollback()
        raise
    else:
        await conn.commit()
    finally:
        _write_lock.release()


async def backup(conn: aiosqlite.Connection, dest_dir: str, keep: int = 14) -> Path:
    Path(dest_dir).mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    dest = Path(dest_dir) / f"app-{stamp}.db"
    target = await aiosqlite.connect(dest)
    try:
        await conn.backup(target)
    finally:
        await target.close()
    olds = sorted(Path(dest_dir).glob("app-*.db"))
    for old in olds[:-keep]:
        old.unlink(missing_ok=True)
    return dest


async def get_setting(conn: aiosqlite.Connection, key: str) -> str | None:
    cur = await conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = await cur.fetchone()
    return row["value"] if row else None


async def set_setting(conn: aiosqlite.Connection, key: str, value: str) -> None:
    await conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    await conn.commit()


# ---------- текущий магазин (мультитенантность, миграция v18) ----------

SHOP_SETTING_KEY = "shop_id"
DEFAULT_SHOP_ID = 1


async def get_shop_id(conn: aiosqlite.Connection) -> int:
    """Текущий магазин из settings, по умолчанию 1.

    Битый/нечисловой/неположительный ключ трактуем как магазин по умолчанию —
    чтение не бросает исключений, чтобы не ронять хендлеры.
    """
    raw = await get_setting(conn, SHOP_SETTING_KEY)
    try:
        sid = int((raw or "").strip())
    except (TypeError, ValueError):
        return DEFAULT_SHOP_ID
    return sid if sid > 0 else DEFAULT_SHOP_ID


async def set_shop_id(conn: aiosqlite.Connection, sid: int) -> None:
    sid = int(sid)
    if sid <= 0:
        raise ValueError("shop_id должен быть положительным.")
    await set_setting(conn, SHOP_SETTING_KEY, str(sid))
