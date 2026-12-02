"""Журнал активности и фича-флаги (сервис владельческой панели).

Все функции async и устойчивы к отсутствию таблиц из v12: при ошибке БД
возвращают пустые значения / False, а не падают — панель должна открываться
даже на старой схеме.

Таблицы: ``activity_log``, ``feature_flags``, ``user_flags`` (см. db/migrate_v12).
``activity_log`` и ``user_stats`` создаются лениво (``ensure_log``/``ensure_stats``):
миграция v12 при старте не запускается, поэтому на чистой базе ``log`` сам
поднимает свою таблицу — иначе журнал молча оставался бы пустым.
"""
from __future__ import annotations

import contextlib

import aiosqlite

RECENT_LIMIT = 30
USER_LIMIT = 15
TOP_LIMIT = 10

# Подписи типов событий для владельческой панели.
KIND_LABELS = {
    "start": "вошёл",
    "register": "зарегистрировался",
    "order": "создал заказ",
    "verify": "отправил паспорт",
    "catalog": "смотрел каталог",
    "search": "искал",
    "webapp": "открыл витрину",
    "visit": "заходил",
}

# user_stats создаётся лениво: таблица нужна только панели, миграцию не трогаем.
_STATS_DDL = """
CREATE TABLE IF NOT EXISTS user_stats (
    user_id    INTEGER PRIMARY KEY,
    tg_id      INTEGER NULL,
    first_seen TEXT    NOT NULL DEFAULT (datetime('now')),
    last_seen  TEXT    NOT NULL DEFAULT (datetime('now')),
    events     INTEGER NOT NULL DEFAULT 0,
    orders     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_user_stats_last ON user_stats(last_seen);
"""

_stats_ready = False

# activity_log тоже создаётся лениво: миграция v12 при старте не запускается,
# поэтому на чистой базе таблицы может не быть, а log() молча глотает ошибку.
_LOG_DDL = """
CREATE TABLE IF NOT EXISTS activity_log (
    id      INTEGER PRIMARY KEY,
    user_id INTEGER NULL,
    tg_id   INTEGER NULL,
    kind    TEXT    NOT NULL,
    detail  TEXT    NOT NULL DEFAULT '',
    at      TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_activity_log_at   ON activity_log(at);
CREATE INDEX IF NOT EXISTS ix_activity_log_user ON activity_log(user_id, at);
"""

_log_ready = False


async def ensure_log(conn: aiosqlite.Connection) -> bool:
    """Ленивая миграция ``activity_log``. True — таблица доступна."""
    global _log_ready
    if _log_ready:
        return True
    try:
        await conn.executescript(_LOG_DDL)
        await conn.commit()
        _log_ready = True
        return True
    except Exception:
        return False


def kind_label(kind: str) -> str:
    """Человеческая подпись типа события (неизвестный kind отдаём как есть)."""
    return KIND_LABELS.get(kind, kind)


async def ensure_stats(conn: aiosqlite.Connection) -> bool:
    """Ленивая миграция ``user_stats``. True — таблица доступна."""
    global _stats_ready
    if _stats_ready:
        return True
    try:
        await conn.executescript(_STATS_DDL)
        await conn.commit()
        _stats_ready = True
        return True
    except Exception:
        return False


async def touch_user(
    conn: aiosqlite.Connection, tg_id: int | None, user_id: int | None = None,
    kind: str = "visit",
) -> None:
    """Отмечает активность пользователя в ``user_stats``. Ошибки глотаем."""
    if not user_id and not tg_id:
        return
    if not await ensure_stats(conn):
        return
    is_order = 1 if kind == "order" else 0
    try:
        await conn.execute(
            "INSERT INTO user_stats(user_id, tg_id, first_seen, last_seen, events, orders) "
            "VALUES(?, ?, datetime('now'), datetime('now'), 1, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "last_seen = datetime('now'), events = events + 1, orders = orders + ?, "
            "tg_id = COALESCE(user_stats.tg_id, excluded.tg_id)",
            (int(user_id or 0), tg_id, is_order, is_order),
        )
        await conn.commit()
    except Exception:
        return


async def stats(conn: aiosqlite.Connection, user_id: int) -> dict:
    """Сводка по пользователю: {first_seen, last_seen, events, orders}. Пусто — нули."""
    empty = {"first_seen": None, "last_seen": None, "events": 0, "orders": 0}
    if not await ensure_stats(conn):
        return empty
    try:
        cur = await conn.execute(
            "SELECT first_seen, last_seen, events, orders FROM user_stats WHERE user_id = ?",
            (user_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row is not None else empty
    except Exception:
        return empty


async def top_users(conn: aiosqlite.Connection, limit: int = TOP_LIMIT) -> list[dict]:
    """Самые активные пользователи: [{user_id, tg_id, events, orders, last_seen, ...}]."""
    if not await ensure_stats(conn):
        return []
    try:
        cur = await conn.execute(
            "SELECT s.user_id, COALESCE(s.tg_id, u.tg_id) AS tg_id, s.events, s.orders, "
            "s.last_seen, u.full_name, u.username "
            "FROM user_stats s LEFT JOIN users u ON u.id = s.user_id "
            "ORDER BY s.events DESC, s.last_seen DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []


async def day_stats(conn: aiosqlite.Connection) -> dict:
    """Сводка на сегодня: {users_total, active_24h, new_7d, orders_total, orders_today}.

    ``active_24h`` считается по ``user_stats.last_seen`` за сутки (fallback —
    по ``activity_log``), поэтому не зависит от размера журнала. Ошибки — нули.
    """
    empty = {
        "users_total": 0, "active_24h": 0, "new_7d": 0,
        "orders_total": 0, "orders_today": 0,
    }
    if not await ensure_stats(conn):
        return empty

    async def _count(sql: str, params: tuple = ()) -> int:
        try:
            cur = await conn.execute(sql, params)
            row = await cur.fetchone()
            return int(row[0] or 0) if row is not None else 0
        except Exception:
            return 0

    active = await _count(
        "SELECT COUNT(DISTINCT COALESCE(user_id, tg_id)) FROM user_stats "
        "WHERE last_seen >= datetime('now', '-1 day')"
    )
    if not active:
        await ensure_log(conn)
        active = await _count(
            "SELECT COUNT(DISTINCT COALESCE(user_id, tg_id)) FROM activity_log "
            "WHERE at >= datetime('now', '-1 day')"
        )
    return {
        "users_total": await _count("SELECT COUNT(*) FROM users"),
        "active_24h": active,
        "new_7d": await _count(
            "SELECT COUNT(*) FROM users WHERE created_at >= datetime('now', '-7 days')"
        ),
        "orders_total": await _count("SELECT COUNT(*) FROM orders"),
        "orders_today": await _count(
            "SELECT COUNT(*) FROM orders WHERE date(created_at) = date('now')"
        ),
    }


async def log(
    conn: aiosqlite.Connection, user_id: int | None, tg_id: int | None,
    kind: str, detail: str = "",
) -> None:
    """Пишет событие в ``activity_log``. Ошибки глотаем: лог не критичен."""
    if not await ensure_log(conn):
        return
    try:
        await conn.execute(
            "INSERT INTO activity_log(user_id, tg_id, kind, detail) VALUES(?, ?, ?, ?)",
            (user_id, tg_id, kind, detail),
        )
        await conn.commit()
    except Exception:
        return


async def recent(conn: aiosqlite.Connection, limit: int = RECENT_LIMIT) -> list[dict]:
    """Последние ``limit`` событий (новые сверху)."""
    try:
        cur = await conn.execute(
            "SELECT id, user_id, tg_id, kind, detail, at FROM activity_log "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


async def user_activity(
    conn: aiosqlite.Connection, user_id: int, limit: int = USER_LIMIT,
) -> list[dict]:
    """События по конкретному пользователю (по внутреннему id)."""
    try:
        cur = await conn.execute(
            "SELECT id, user_id, tg_id, kind, detail, at FROM activity_log "
            "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


async def human_activity(
    conn: aiosqlite.Connection, limit: int = RECENT_LIMIT,
) -> list[dict]:
    """События для панели: id, user_id, tg_id, at, kind, label, detail, who.

    ``who`` — имя и @username из ``users`` (если пользователь найден).
    """
    try:
        cur = await conn.execute(
            "SELECT a.id, a.user_id, a.tg_id, a.kind, a.detail, a.at, "
            "COALESCE(u.full_name, '') AS full_name, COALESCE(u.username, '') AS username "
            "FROM activity_log a LEFT JOIN users u ON u.id = a.user_id "
            "ORDER BY a.id DESC LIMIT ?",
            (limit,),
        )
        rows = [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []
    for r in rows:
        r["label"] = kind_label(r["kind"])
        who = r.pop("full_name") or ""
        uname = r.pop("username") or ""
        if uname:
            who = f"{who} @{uname}".strip()
        r["who"] = who or (f"tg {r['tg_id']}" if r.get("tg_id") else "система")
    return rows


async def filtered_activity(
    conn: aiosqlite.Connection, kinds: tuple[str, ...] | None = None,
    limit: int = RECENT_LIMIT,
) -> list[dict]:
    """То же, что ``human_activity``, но с фильтром по набору ``kinds``."""
    if not kinds:
        return await human_activity(conn, limit)
    marks = ",".join("?" for _ in kinds)
    try:
        cur = await conn.execute(
            "SELECT a.id, a.user_id, a.tg_id, a.kind, a.detail, a.at, "
            "COALESCE(u.full_name, '') AS full_name, COALESCE(u.username, '') AS username "
            f"FROM activity_log a LEFT JOIN users u ON u.id = a.user_id "
            f"WHERE a.kind IN ({marks}) ORDER BY a.id DESC LIMIT ?",
            (*kinds, limit),
        )
        rows = [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []
    for r in rows:
        r["label"] = kind_label(r["kind"])
        who = r.pop("full_name") or ""
        uname = r.pop("username") or ""
        if uname:
            who = f"{who} @{uname}".strip()
        r["who"] = who or (f"tg {r['tg_id']}" if r.get("tg_id") else "система")
    return rows


async def log_action(
    conn: aiosqlite.Connection, user_id: int | None, tg_id: int | None,
    kind: str, detail: str = "",
) -> None:
    """Пишет событие в журнал и обновляет ``user_stats``; никогда не бросает."""
    with contextlib.suppress(Exception):
        await log(conn, user_id, tg_id, kind, detail)
    with contextlib.suppress(Exception):
        await touch_user(conn, tg_id, user_id, kind)


async def is_enabled(
    conn: aiosqlite.Connection, user_id: int, flag: str,
) -> bool:
    """Флаг включён, если он включён глобально И не выключен персонально.

    Нет строки в ``feature_flags`` — считаем включённым (по умолчанию да).
    Есть строка в ``user_flags`` — персональный запрет (off).
    """
    try:
        cur = await conn.execute(
            "SELECT enabled FROM feature_flags WHERE key = ?", (flag,),
        )
        row = await cur.fetchone()
        if row is not None and not int(row["enabled"]):
            return False
        cur = await conn.execute(
            "SELECT 1 FROM user_flags WHERE user_id = ? AND flag = ?",
            (user_id, flag),
        )
        return await cur.fetchone() is None
    except Exception:
        return False


async def banned_flags(conn: aiosqlite.Connection, user_id: int) -> set[str]:
    """Множество персонально запрещённых флагов пользователя."""
    try:
        cur = await conn.execute(
            "SELECT flag FROM user_flags WHERE user_id = ?", (user_id,),
        )
        return {r["flag"] for r in await cur.fetchall()}
    except Exception:
        return set()


async def toggle_user_flag(
    conn: aiosqlite.Connection, user_id: int, flag: str,
) -> bool:
    """Переключает персональный запрет. Возвращает новое состояние: True — запрещён."""
    try:
        cur = await conn.execute(
            "SELECT 1 FROM user_flags WHERE user_id = ? AND flag = ?",
            (user_id, flag),
        )
        exists = await cur.fetchone() is not None
        if exists:
            await conn.execute(
                "DELETE FROM user_flags WHERE user_id = ? AND flag = ?",
                (user_id, flag),
            )
        else:
            await conn.execute(
                "INSERT INTO user_flags(user_id, flag) VALUES(?, ?)",
                (user_id, flag),
            )
        await conn.commit()
        return not exists
    except Exception:
        return False


async def global_flags(conn: aiosqlite.Connection) -> list[dict]:
    """Все глобальные флаги: [{key, enabled, note}]."""
    try:
        cur = await conn.execute(
            "SELECT key, enabled, note FROM feature_flags ORDER BY key",
        )
        return [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []


async def toggle_global(conn: aiosqlite.Connection, key: str) -> bool | None:
    """Переключает глобальный флаг. Возвращает новое значение или None (нет флага)."""
    try:
        cur = await conn.execute(
            "SELECT enabled FROM feature_flags WHERE key = ?", (key,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        new = 0 if int(row["enabled"]) else 1
        await conn.execute(
            "UPDATE feature_flags SET enabled = ? WHERE key = ?", (new, key),
        )
        await conn.commit()
        return bool(new)
    except Exception:
        return None
