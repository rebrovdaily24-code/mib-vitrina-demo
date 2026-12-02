"""Отзывы на товары: добавление, список, средняя оценка, право на отзыв.

Таблица ``reviews`` — из ``db/migrate_v13``. Один отзыв на пару
(пользователь, товар): повторный ``add_review`` обновляет оценку и текст.
Оставить отзыв можно только по купленному товару — в заказе партнёра со
статусом delivered/closed (``can_review``).

Модуль не тянет routers: только aiosqlite + db.engine.
"""
from __future__ import annotations

import aiosqlite

from db.engine import transaction

# статусы заказа, по которым товар считается полученным
REVIEW_STATUSES: tuple[str, ...] = ("delivered", "closed")
MIN_RATING, MAX_RATING = 1, 5
MAX_TEXT = 1000


def normalize_rating(rating: object) -> int:
    """int 1..5 или ValueError — используется и API, и тестами."""
    try:
        value = int(rating)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError("Оценка — целое число от 1 до 5.") from exc
    if not MIN_RATING <= value <= MAX_RATING:
        raise ValueError("Оценка — целое число от 1 до 5.")
    return value


def normalize_text(text: object) -> str:
    return str(text or "").strip()[:MAX_TEXT]


async def add_review(
    conn: aiosqlite.Connection,
    product_id: int,
    user_id: int,
    tg_id: int,
    rating: int,
    text: str = "",
) -> int:
    """Создаёт или обновляет отзыв. Возвращает id строки."""
    rating = normalize_rating(rating)
    text = normalize_text(text)
    async with transaction(conn):
        await conn.execute(
            "INSERT INTO reviews(product_id, user_id, tg_id, rating, text) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id, product_id) DO UPDATE SET "
            "rating = excluded.rating, text = excluded.text, "
            "created_at = datetime('now')",
            (product_id, user_id, tg_id, rating, text),
        )
        cur = await conn.execute(
            "SELECT id FROM reviews WHERE user_id = ? AND product_id = ?",
            (user_id, product_id),
        )
        row = await cur.fetchone()
    return int(row["id"]) if row is not None else 0


async def list_reviews(
    conn: aiosqlite.Connection, product_id: int, limit: int = 20
) -> list[dict]:
    """Свежие отзывы первыми: [{id, rating, text, created_at, author}]."""
    cur = await conn.execute(
        "SELECT r.id, r.rating, r.text, r.created_at, "
        "COALESCE(NULLIF(u.full_name, ''), NULLIF(u.username, ''), 'Покупатель') AS author "
        "FROM reviews r LEFT JOIN users u ON u.id = r.user_id "
        "WHERE r.product_id = ? ORDER BY r.created_at DESC, r.id DESC LIMIT ?",
        (product_id, max(1, int(limit))),
    )
    return [
        {
            "id": int(r["id"]),
            "rating": int(r["rating"]),
            "text": r["text"] or "",
            "created_at": r["created_at"],
            "author": r["author"],
        }
        for r in await cur.fetchall()
    ]


async def rating_summary(conn: aiosqlite.Connection, product_id: int) -> dict:
    """{avg, count}; avg округлён до 1 знака, пусто — avg=0.0, count=0."""
    cur = await conn.execute(
        "SELECT AVG(rating) AS avg, COUNT(*) AS n FROM reviews WHERE product_id = ?",
        (product_id,),
    )
    row = await cur.fetchone()
    count = int(row["n"] or 0) if row is not None else 0
    avg = float(row["avg"] or 0) if row is not None else 0.0
    return {"avg": round(avg, 1), "count": count}


async def can_review(
    conn: aiosqlite.Connection,
    product_id: int,
    user_id: int,
    tg_id: int | None = None,
) -> bool:
    """True, если у пользователя есть доставленный/закрытый заказ с этим товаром.

    ``tg_id`` не используется в SQL (заказ привязан к внутреннему ``user_id``),
    параметр оставлен для согласованного вызова из API.
    """
    if int(user_id) <= 0:
        return False
    marks = ",".join("?" for _ in REVIEW_STATUSES)
    cur = await conn.execute(
        "SELECT 1 FROM orders o JOIN order_items i ON i.order_id = o.id "
        f"WHERE o.partner_id = ? AND i.product_id = ? AND o.status IN ({marks}) LIMIT 1",
        (user_id, product_id, *REVIEW_STATUSES),
    )
    return await cur.fetchone() is not None
