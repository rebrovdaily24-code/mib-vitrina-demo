"""Оплата заказа из Mini App — вызываемый помощник для webapp/server.py.

Этот модуль НЕ регистрирует маршруты (чтобы не дублировать роутинг в
server.py). Он даёт одну функцию ``pay_url_for_order``, которую веб-сервер
вызывает после ``repo.create_order`` / по запросу клиента.

Вставка в server.py (см. отчёт) сводится к трём строкам на эндпоинт.
"""
from __future__ import annotations

import logging

import aiosqlite

from services import invoice_webapp
from services.invoice_webapp import NOT_CONNECTED

log = logging.getLogger("webapp.pay")


async def pay_url_for_order(
    conn: aiosqlite.Connection,
    bot_provider_token: str,
    bot,
    order_id: int,
    *,
    currency: str = "RUB",
) -> dict:
    """Ссылка на оплату заказа.

    Возвращает JSON-совместимый dict:
    * ``{"ok": True, "url": str, "provider": "telegram"}`` — ссылка готова;
    * ``{"ok": False, "error": str, "code": "..."}`` — не получилось.

    ``bot`` может быть None (передаётся внешний aiogram.Bot веб-сервера) —
    тогда ссылку создать нельзя, но и падать не надо.
    """
    if not (bot_provider_token or "").strip():
        return {"ok": False, "error": NOT_CONNECTED, "code": "pay_not_connected"}
    if bot is None:
        return {"ok": False, "error": "бот не инициализирован", "code": "no_bot"}
    url, err = await invoice_webapp.invoice_link_for_order(
        conn, bot, order_id, provider_token=bot_provider_token, currency=currency,
    )
    if url is None:
        code = {
            "заказ не найден": "not_found",
            "заказ уже оплачен": "already_paid",
            NOT_CONNECTED: "pay_not_connected",
        }.get(err, "pay_error")
        return {"ok": False, "error": err, "code": code}
    return {"ok": True, "url": url, "provider": "telegram"}
