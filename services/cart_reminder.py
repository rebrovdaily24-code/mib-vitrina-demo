"""Брошенная корзина Mini App.

Корзина живёт на клиенте (localStorage), сервер о ней не знает. Поэтому
клиент шлёт «пинг» (``handle_cart_ping``), когда добавляет товар, — сервер
запоминает время в ``cart_pings`` (одна строка на tg_id). Если за ``hours``
часов после пинга заказ так и не оформлен — ``remind`` шлёт напоминание и
удаляет запись.

Таблица создаётся лениво (``CREATE TABLE IF NOT EXISTS``) при первом вызове:
схема — не наша зона, миграция v14 добавляет только ``orders.paid_at``.
"""
from __future__ import annotations

import logging

import aiosqlite
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

log = logging.getLogger("partnerbot.cart_reminder")

DDL = """
CREATE TABLE IF NOT EXISTS cart_pings (
    user_id   INTEGER PRIMARY KEY,                  -- tg_id пользователя
    last_ping TEXT    NOT NULL DEFAULT (datetime('now')),
    items     INTEGER NOT NULL DEFAULT 0,           -- сколько позиций в корзине
    sent_at   TEXT    NULL                          -- когда уже напомнили
);
"""


async def _ensure_table(conn: aiosqlite.Connection) -> None:
    await conn.executescript(DDL)
    await conn.commit()


async def mark(bot: Bot | None, conn: aiosqlite.Connection, tg_id: int, items_count: int) -> None:
    """Отмечает активность корзины: обновляет/вставляет строку пинга."""
    if not tg_id or items_count <= 0:
        return
    await _ensure_table(conn)
    await conn.execute(
        "INSERT INTO cart_pings(user_id, last_ping, items, sent_at) "
        "VALUES(?, datetime('now'), ?, NULL) "
        "ON CONFLICT(user_id) DO UPDATE SET "
        "last_ping = datetime('now'), items = excluded.items, sent_at = NULL",
        (int(tg_id), int(items_count)),
    )
    await conn.commit()


async def handle_cart_ping(conn: aiosqlite.Connection, bot: Bot | None, tg_id: int, items: int = 1) -> dict:
    """Серверная точка входа для /api/cart/ping. Возвращает {"ok": True, "items": n}."""
    await mark(bot, conn, tg_id, items)
    return {"ok": True, "items": int(items)}


async def remind(bot: Bot, conn: aiosqlite.Connection, hours: int = 24) -> int:
    """Напоминает тем, у кого корзина «висит» дольше ``hours`` без заказа.

    Ищем пинги старше N часов с ``sent_at IS NULL`` и без заказа партнёра за
    это же окно (``orders.created_at``). Отправили — удаляем запись.
    Возвращает число доставленных напоминаний.
    """
    await _ensure_table(conn)
    cur = await conn.execute(
        "SELECT p.user_id, p.items FROM cart_pings p "
        "JOIN users u ON u.tg_id = p.user_id "
        "WHERE p.last_ping < datetime('now', ?) AND p.sent_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM orders o "
        "  WHERE o.partner_id = u.id AND o.created_at >= datetime('now', ?))",
        (f"-{int(hours)} hours", f"-{int(hours)} hours"),
    )
    rows = await cur.fetchall()
    sent = 0
    for r in rows:
        try:
            await bot.send_message(
                int(r["user_id"]),
                "🛒 В корзине остались товары — они не заказаны.\n"
                "Откройте магазин, чтобы завершить оформление.",
            )
            sent += 1
        except TelegramAPIError:
            log.warning("напоминание о корзине не доставлено: %s", r["user_id"])
        await conn.execute("DELETE FROM cart_pings WHERE user_id = ?", (int(r["user_id"]),))
    if rows:
        await conn.commit()
    return sent
