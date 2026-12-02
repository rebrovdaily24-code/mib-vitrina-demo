"""Промокоды и тарифы доставки.

Без сети: вся логика — над таблицами promo_codes/promo_uses (см.
db/migrate_v9.py). Валидация отделена от применения: ``validate`` только
читает и объясняет отказ, ``apply`` атомарно списывает лимит и пишет журнал.

Также здесь живут фиксированные цены доставки и их человекочитаемые
подписи — их используют шаг доставки заказа и подтверждение.
"""
from __future__ import annotations

import aiosqlite

from db.engine import transaction

KINDS = ("percent", "fixed")

# Код способа доставки -> цена (руб). pickup = самовывоз, бесплатно.
DELIVERY: dict[str, float] = {
    "pvz": 200.0,      # ПВЗ
    "courier": 400.0,  # Курьер
    "post": 350.0,     # Почта
    "pickup": 0.0,     # Самовывоз
}

DELIVERY_LABELS: dict[str, str] = {
    "pvz": "ПВЗ",
    "courier": "Курьер",
    "post": "Почта",
    "pickup": "Самовывоз",
}

MAX_CODE_LEN = 32
MAX_PERCENT = 100.0


class PromoError(Exception):
    """Промокод не применим — текст показываем пользователю как есть."""


def normalize(code: str | None) -> str:
    """Код храним и сравниваем в UPPER без пробелов по краям."""
    return (code or "").strip().upper()


def delivery_cost(method: str | None) -> float:
    """Стоимость доставки по коду способа; неизвестный код — 0."""
    return float(DELIVERY.get((method or "").strip(), 0.0))


def delivery_label(method: str | None) -> str:
    return DELIVERY_LABELS.get((method or "").strip(), (method or "").strip() or "—")


def compute(kind: str, value: float, total: float) -> float:
    """Сумма скидки: percent — доля от total, fixed — сумма, не больше total.

    Округление до копеек. Отрицательный итог не возвращаем.
    """
    total = max(0.0, float(total or 0))
    value = max(0.0, float(value or 0))
    if kind == "percent":
        discount = total * min(value, MAX_PERCENT) / 100.0
    elif kind == "fixed":
        discount = value
    else:
        raise PromoError(f"Неизвестный тип скидки: {kind}.")
    return round(min(discount, total), 2)


async def _get_row(conn: aiosqlite.Connection, code: str) -> aiosqlite.Row | None:
    cur = await conn.execute("SELECT * FROM promo_codes WHERE code = ?", (normalize(code),))
    return await cur.fetchone()


async def validate(conn: aiosqlite.Connection, code: str, total: float) -> dict:
    """Проверяет код для заказа на сумму ``total``. Возвращает строку promo_codes.

    Бросает PromoError с понятным текстом, если код нельзя применить.
    """
    norm = normalize(code)
    if not norm:
        raise PromoError("Промокод не указан.")
    row = await _get_row(conn, norm)
    if row is None:
        raise PromoError(f"Промокод {norm} не найден.")
    if not int(row["active"]):
        raise PromoError(f"Промокод {norm} отключён.")
    expires = row["expires_at"]
    if expires:
        cur = await conn.execute("SELECT datetime('now') > datetime(?) AS expired", (expires,))
        check = await cur.fetchone()
        if check is not None and int(check["expired"]):
            raise PromoError(f"Срок действия промокода {norm} истёк.")
    max_uses = int(row["max_uses"] or 0)
    if max_uses and int(row["used"]) >= max_uses:
        raise PromoError(f"Лимит использований промокода {norm} исчерпан.")
    min_total = float(row["min_total"] or 0)
    if float(total or 0) < min_total:
        raise PromoError(
            f"Промокод {norm} действует от {min_total:.2f} ₽ (в заказе {float(total or 0):.2f} ₽)."
        )
    return dict(row)


async def preview(conn: aiosqlite.Connection, code: str, total: float) -> float:
    """Скидка без применения — для показа в подтверждении. PromoError при отказе."""
    row = await validate(conn, code, total)
    return compute(row["kind"], float(row["value"]), total)


async def apply(
    conn: aiosqlite.Connection, code: str, order_id: int, user_id: int, total: float,
) -> float:
    """Атомарно применяет код: +1 к used, запись в promo_uses. Возвращает скидку.

    Проверка «не превышен лимит» и увеличение used — в одной транзакции,
    чтобы параллельные заказы не пробили max_uses.
    """
    async with transaction(conn):
        row = await validate(conn, code, total)
        updated = await conn.execute(
            "UPDATE promo_codes SET used = used + 1 "
            "WHERE id = ? AND (max_uses = 0 OR used < max_uses)",
            (int(row["id"]),),
        )
        if updated.rowcount == 0:
            raise PromoError(f"Лимит использований промокода {normalize(code)} исчерпан.")
        discount = compute(row["kind"], float(row["value"]), total)
        await conn.execute(
            "INSERT INTO promo_uses(promo_id, order_id, user_id, amount) VALUES(?,?,?,?)",
            (int(row["id"]), int(order_id), int(user_id), discount),
        )
    return discount


async def get_promo(conn: aiosqlite.Connection, code: str) -> dict | None:
    row = await _get_row(conn, code)
    return dict(row) if row else None


async def list_promos(conn: aiosqlite.Connection, *, limit: int = 50) -> list[dict]:
    cur = await conn.execute(
        "SELECT * FROM promo_codes ORDER BY id DESC LIMIT ?", (int(limit),)
    )
    return [dict(r) for r in await cur.fetchall()]


async def create_promo(
    conn: aiosqlite.Connection,
    code: str,
    kind: str,
    value: float,
    *,
    min_total: float = 0.0,
    max_uses: int = 0,
    expires_at: str | None = None,
) -> dict:
    """Создаёт промокод для админа. PromoError при невалидных данных/дубле."""
    norm = normalize(code)
    if not norm:
        raise PromoError("Код промокода пуст.")
    if len(norm) > MAX_CODE_LEN:
        raise PromoError(f"Код длиннее {MAX_CODE_LEN} символов.")
    if not all(c.isalnum() or c in "-_" for c in norm):
        raise PromoError("В коде допустимы буквы, цифры, «-» и «_».")
    if kind not in KINDS:
        raise PromoError("Тип: percent (процент) или fixed (фиксированная сумма).")
    value = float(value)
    if value <= 0:
        raise PromoError("Значение скидки должно быть больше нуля.")
    if kind == "percent" and value > MAX_PERCENT:
        raise PromoError("Процент скидки не может быть больше 100.")
    if float(min_total) < 0:
        raise PromoError("Порог суммы не может быть отрицательным.")
    if int(max_uses) < 0:
        raise PromoError("Лимит использований не может быть отрицательным.")
    async with transaction(conn):
        exists = await _get_row(conn, norm)
        if exists is not None:
            raise PromoError(f"Промокод {norm} уже существует.")
        await conn.execute(
            "INSERT INTO promo_codes(code, kind, value, min_total, max_uses, expires_at) "
            "VALUES(?,?,?,?,?,?)",
            (norm, kind, value, float(min_total), int(max_uses), expires_at or None),
        )
    result = await get_promo(conn, norm)
    assert result is not None  # noqa: S101
    return result


async def deactivate(conn: aiosqlite.Connection, code: str) -> bool:
    """Выключает код. Возвращает True, если он был активен (что-то поменяли)."""
    async with transaction(conn):
        cur = await conn.execute(
            "UPDATE promo_codes SET active = 0 WHERE code = ? AND active = 1", (normalize(code),)
        )
        return cur.rowcount > 0
