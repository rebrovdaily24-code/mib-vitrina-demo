"""Ссылка на оплату заказа для Mini App (Telegram Payments).

Mini App не умеет открывать invoice напрямую — фронт открывает URL из
``Bot.create_invoice_link`` (веб-приложение оплаты Telegram). После оплаты
бот получает ``successful_payment`` с ``payload = "order:<id>"``, который
разбирает ``services.payments`` (там же применение платежа к заказу).

Если платёжный токен не задан — оплата картой не подключена:
возвращаем ``(None, "оплата картой не подключена")``.
"""
from __future__ import annotations

import logging

import aiosqlite
from aiogram import Bot

from db import repo
from services.payments import PaymentError, build_invoice

log = logging.getLogger("partnerbot.invoice_webapp")

NOT_CONNECTED = "оплата картой не подключена"
MAX_TIP_RUB = 1000


async def make_invoice_link(
    bot: Bot, order: repo.Order, currency: str = "RUB", *, provider_token: str,
) -> tuple[str | None, str]:
    """Создаёт ссылку на оплату заказа. Возвращает (url | None, ошибка-или-"").

    payload совместим с ``services.payments.parse_payload``: ``order:<id>``.
    """
    if not (provider_token or "").strip():
        return None, NOT_CONNECTED
    try:
        title, description, prices = build_invoice(order, currency=currency)
    except PaymentError as exc:
        return None, str(exc)
    try:
        url = await bot.create_invoice_link(
            title=title,
            description=description,
            payload=f"order:{order.id}",
            currency=currency,
            prices=prices,
            provider_token=provider_token,
            max_tip_amount=MAX_TIP_RUB * 100,
            suggested_tip_amounts=[MAX_TIP_RUB * 100 // 10],
        )
    except Exception as exc:  # noqa: BLE001 — сеть/Telegram: не роняем обработчик
        log.warning("create_invoice_link не удался для %s: %s", order.id, exc)
        return None, "не удалось создать ссылку на оплату"
    return url, ""


async def invoice_link_for_order(
    conn: aiosqlite.Connection, bot: Bot, order_id: int, *, provider_token: str,
    currency: str = "RUB",
) -> tuple[str | None, str]:
    """Загрузка заказа по id + make_invoice_link. Для вызова из веб-сервера."""
    order = await repo.get_order(conn, order_id)
    if order is None:
        return None, "заказ не найден"
    if order.payment_status == "paid":
        return None, "заказ уже оплачен"
    return await make_invoice_link(bot, order, currency, provider_token=provider_token)
