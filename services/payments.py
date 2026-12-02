"""Приём оплаты покупателя через Telegram Payments.

Работает без сайта: бот выставляет счёт, Telegram (провайдер) принимает
деньги и возвращает апдейт `successful_payment`. Провайдер задаётся в
конфиге (по умолчанию — тестовый `PROVIDER_TOKEN_TEST` для песочницы).

Если платёжный токен не задан — модуль выключен, оплата только отмечается
вручную (прежнее поведение).
"""
from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.types import LabeledPrice

from db import repo

log = logging.getLogger("partnerbot.payments")

# Тестовый провайдер Telegram: карта 4242 4242 4242 4242, любой CVV и дата
PROVIDER_TOKEN_TEST = ""

INVOICE_TITLE = "Оплата заказа"


class PaymentError(Exception):
    """Ошибка выставления счёта с человеческим текстом."""


def build_invoice(order: repo.Order, *, currency: str = "RUB") -> tuple[str, str, list[LabeledPrice]]:
    """(title, description, prices) для sendInvoice.

    Сумма — в копейках/центах, как требует Telegram.
    """
    items = []
    for _pid, size, qty, price in order.items:
        items.append(f"{size} × {qty} — {price * qty:.0f}")
    description = f"Заказ {order.number}\n" + "\n".join(items)
    if len(description) > 255:
        description = description[:252] + "..."
    amount = int(round(order.total * 100))
    if amount <= 0:
        raise PaymentError("Сумма заказа равна нулю — счёт выставить нельзя.")
    prices = [LabeledPrice(label=f"Заказ {order.number}", amount=amount)]
    return INVOICE_TITLE, description, prices


def is_enabled(provider_token: str) -> bool:
    return bool(provider_token.strip())


async def send_invoice(
    bot: Bot, chat_id: int, order: repo.Order, *, provider_token: str,
    currency: str = "RUB", test: bool = False,
) -> int:
    """Отправляет счёт покупателю. Возвращает message_id.

    `payload` несёт order.id — по нему обновим оплату в successful_payment.
    """
    if not is_enabled(provider_token):
        raise PaymentError(
            "Приём оплаты не подключён: задайте PAYMENT_PROVIDER_TOKEN (см. УСТАНОВКА.md)."
        )
    if test:
        provider_token = ""  # тестовый режим: Telegram берёт свой песочный провайдер
    title, description, prices = build_invoice(order, currency=currency)
    msg = await bot.send_invoice(
        chat_id=chat_id,
        title=title,
        description=description,
        payload=f"order:{order.id}",
        provider_token=provider_token,
        currency=currency,
        prices=prices,
        start_parameter=f"order-{order.id}",
    )
    return msg.message_id


def parse_payload(payload: str) -> int | None:
    """'order:42' -> 42."""
    if not payload.startswith("order:"):
        return None
    raw = payload.split(":", 1)[1]
    return int(raw) if raw.isdigit() else None


async def apply_successful_payment(
    conn, order_id: int, *, amount_minor_units: int, currency: str,
) -> tuple[bool, str]:
    """Помечает заказ оплаченным. Возвращает (изменилось, сообщение)."""
    order = await repo.get_order(conn, order_id)
    if order is None:
        return False, "Заказ не найден — платёж не привязан."
    if order.payment_status == "paid":
        return False, f"Заказ {order.number} уже был оплачен."
    amount = amount_minor_units / 100
    if abs(amount - order.total) > 1:
        log.warning(
            "сумма платежа %s ≠ сумма заказа %s для %s", amount, order.total, order.number
        )
    await repo.set_payment(
        conn, order_id, status="paid", method=f"Telegram Payments ({currency})", amount=amount,
    )
    return True, f"Заказ {order.number} оплачен на {amount:.0f} ₽"
