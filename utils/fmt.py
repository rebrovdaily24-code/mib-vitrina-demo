"""Форматирование текстов для бота."""
from __future__ import annotations

from db.repo import PARTNER_STATUS_LABELS, VERIFICATION_LABELS, Order, Product, User

PAYMENT_LABELS = {"unpaid": "не оплачен", "paid": "оплачен", "refunded": "возврат"}


def money(v: float) -> str:
    """Целое — без копеек, дробное — с двумя знаками; пробел как разделитель."""
    if v == int(v):
        return f"{int(v):,} ₽".replace(",", " ")
    return f"{v:,.2f} ₽".replace(",", " ")


def money_signed(v: float) -> str:
    """Сумма со знаком: ``+1 335 ₽`` / ``−500 ₽`` (минус — U+2212)."""
    body = money(abs(v))
    if v > 0:
        return f"+{body}"
    if v < 0:
        return f"\u2212{body}"
    return "0 ₽"


def status(order: Order) -> str:
    label = PARTNER_STATUS_LABELS.get(order.status, order.status)
    pay = PAYMENT_LABELS.get(order.payment_status, "")
    return f"{label} · {pay}"


def order_card(order: Order, product_names: dict[int, str] | None = None) -> str:
    names = product_names or {}
    lines = [
        f"<b>{order.number}</b> · {status(order)}",
        f"Партнёр: @{order.partner_username or '—'}",
        "",
    ]
    for pid, size, qty, price in order.items:
        name = names.get(pid, f"#{pid}")
        lines.append(f"• {name} · {size} · {qty} шт × {money(price)}")
    lines.append("")
    lines.append(f"<b>Итого: {money(order.total)}</b>")
    if order.customer_name:
        lines.append(f"Получатель: {order.customer_name}, {order.customer_phone}")
    if order.address:
        lines.append(f"Адрес: {order.address}")
    if order.track_no:
        lines.append(f"Трек: {order.track_no}")
    if order.pay_method:
        lines.append(f"Оплата: {order.pay_method} · {money(order.pay_amount)}")
    return "\n".join(lines)


def product_line(p: Product) -> str:
    avail = p.available
    sizes = ", ".join(f"{s}:{q}" for s, q in avail.items() if q > 0) or "нет в наличии"
    return f"<b>{p.name}</b> · {p.brand}\n{money(p.price)} · {sizes}"


def profile(user: User, bal: dict, req: dict | None, stats: dict) -> str:
    req_line = (
        f"{req['bank']} {req['card_mask']}" if req else "не заполнены"
    )
    verify = VERIFICATION_LABELS.get(user.verification_status, "не пройдена")
    buyout = "без выкупа" if user.no_buyout else "с выкупом"
    code = user.partner_code or "—"
    return (
        f"👤 <b>Профиль партнёра</b>\n"
        f" <b>{user.full_name or 'без имени'}</b> · ID <code>{code}</code>\n"
        f" @{user.username or '—'}\n"
        f" Реквизиты: {req_line}\n"
        f" Верификация: <b>{verify}</b> · заказы {buyout}\n\n"
        f"💰 <b>Баланс</b>\n"
        f" Начислено: {money(bal['total'])}\n"
        f" К выплате: <b>{money(bal['available'])}</b>\n"
        f" В заявках: {money(bal['pending'])}\n"
        f" Выплачено: {money(bal['paid'])}\n\n"
        f"📦 <b>Заказы</b>\n"
        f" Всего: {stats['orders']} · на сумму {money(stats['sum'])}\n"
        f" Средний чек: {money(stats['avg_check'])} · отмен: {stats['cancel_rate']}%"
    )
