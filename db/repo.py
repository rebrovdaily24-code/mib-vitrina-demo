"""Доступ к данным: пользователи, склад с резервом, заказы, деньги."""
from __future__ import annotations

import random
import string
from dataclasses import dataclass, field

import aiosqlite

from db.engine import (
    DEFAULT_SHOP_ID,
    SHOP_SETTING_KEY,
    get_setting,
    get_shop_id,
    set_setting,
    transaction,
)

# ---------- модели ----------


@dataclass
class User:
    id: int
    tg_id: int
    username: str
    full_name: str
    phone: str
    city: str
    role: str
    status: str
    partner_code: str | None
    rate: float
    verified: bool = False
    passport_file_id: str = ""
    verification_status: str = "none"  # none|pending|approved|rejected
    verified_at: str | None = None
    no_buyout: bool = False
    # v7: документы верификации (колонки могут отсутствовать до миграции)
    passport_photo_id: str = ""
    passport_video_id: str = ""
    passport_selfie_id: str = ""
    verification_note: str = ""


@dataclass
class Product:
    id: int
    sku: str
    name: str
    brand: str
    price: float
    cost: float
    category: str = ""
    sizes: dict[str, int] = field(default_factory=dict)      # всего на складе
    reserved: dict[str, int] = field(default_factory=dict)   # зарезервировано

    @property
    def available(self) -> dict[str, int]:
        return {s: q - self.reserved.get(s, 0) for s, q in self.sizes.items()}

    @property
    def total_available(self) -> int:
        return sum(self.available.values())


@dataclass
class Order:
    id: int
    number: str
    partner_id: int
    status: str
    payment_status: str
    total: float
    customer_name: str
    customer_phone: str
    address: str
    pay_method: str
    pay_amount: float
    track_no: str
    created_at: str
    items: list[tuple[int, str, int, float]] = field(default_factory=list)  # pid,size,qty,price
    partner_username: str = ""


PARTNER_STATUS_LABELS = {
    "created": "К отправке",
    "confirmed": "Принят",
    "packed": "Упаковано",
    "shipped": "Отправлен",
    "delivered": "Доставлен",
    "cancelled": "Отменён",
    "returned": "Возврат",
    "closed": "Закрыт",
}

ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "created": ("confirmed", "cancelled"),
    "confirmed": ("packed", "cancelled"),
    "packed": ("shipped", "cancelled"),
    "shipped": ("delivered",),
    "delivered": ("closed", "returned"),
    "returned": ("closed",),
    "cancelled": (),
    "closed": (),
}


class RepoError(Exception):
    """Бизнес-ошибка с человеческим текстом для бота."""


async def _ensure_shop_schema(conn: aiosqlite.Connection) -> None:
    """Ленивая v18 на самом ``conn`` (см. ``migrate_v18.ensure_schema_in_place``).

    Нужна для баз, поднятых без v18 (в т.ч. до обновления). На обычной базе
    проверка ``_sid`` видит ``shop_id`` и сюда не заходит.
    """
    from db import migrate_v18

    await migrate_v18.ensure_schema_in_place(conn)
    await conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SHOP_SETTING_KEY, str(DEFAULT_SHOP_ID)),
    )
    await conn.commit()


async def _sid(conn: aiosqlite.Connection) -> int:
    """Текущий магазин (settings 'shop_id', по умолчанию 1). Без кэша."""
    cur = await conn.execute("PRAGMA table_info(users)")
    if not any(row["name"] == "shop_id" for row in await cur.fetchall()):
        await _ensure_shop_schema(conn)
    return await get_shop_id(conn)


def _row_user(r: aiosqlite.Row) -> User:
    keys = r.keys()
    # колонки верификации могут отсутствовать в базе, созданной до миграции v4
    no_buyout = bool(r["no_buyout"]) if "no_buyout" in keys else False
    verified = bool(r["verified"]) if "verified" in keys else False
    return User(
        id=r["id"], tg_id=r["tg_id"], username=r["username"], full_name=r["full_name"],
        phone=r["phone"], city=r["city"], role=r["role"], status=r["status"],
        partner_code=r["partner_code"], rate=r["rate"],
        verified=verified,
        passport_file_id=(r["passport_file_id"] if "passport_file_id" in keys else "") or "",
        verification_status=(r["verification_status"] if "verification_status" in keys else "") or "none",
        verified_at=r["verified_at"] if "verified_at" in keys else None,
        no_buyout=no_buyout and verified,
        passport_photo_id=(r["passport_photo_id"] if "passport_photo_id" in keys else "") or "",
        passport_video_id=(r["passport_video_id"] if "passport_video_id" in keys else "") or "",
        passport_selfie_id=(r["passport_selfie_id"] if "passport_selfie_id" in keys else "") or "",
        verification_note=(r["verification_note"] if "verification_note" in keys else "") or "",
    )


# ---------- пользователи ----------


async def get_user(conn: aiosqlite.Connection, tg_id: int) -> User | None:
    """Пользователь текущего магазина. tg_id уникален глобально, но чужой
    магазин не виден: поиск фильтруется по shop_id, отсутствие -> None."""
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM users WHERE tg_id = ? AND shop_id = ?", (tg_id, sid)
    )
    row = await cur.fetchone()
    return _row_user(row) if row else None


async def get_user_by_id(conn: aiosqlite.Connection, user_id: int) -> User | None:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM users WHERE id = ? AND shop_id = ?", (user_id, sid)
    )
    row = await cur.fetchone()
    return _row_user(row) if row else None


async def ensure_user(
    conn: aiosqlite.Connection, tg_id: int, username: str, full_name: str,
    *, role: str = "partner", status: str = "pending",
) -> User:
    """Создаёт или обновляет username/имя. Роль и статус не перезаписываются.

    ``tg_id`` уникален глобально (не на магазин): если такой человек уже
    зарегистрирован в другом магазине, открываем понятную ошибку, а не
    ``IntegrityError``. Шарить аккаунт между магазинами не разрешаем.
    """
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT shop_id FROM users WHERE tg_id = ?", (tg_id,)
    )
    row = await cur.fetchone()
    if row is not None and int(row["shop_id"]) != int(sid):
        raise RepoError("Этот Telegram-аккаунт уже привязан к другому магазину.")
    await conn.execute(
        "INSERT INTO users(tg_id, username, full_name, role, status, shop_id) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(tg_id) DO UPDATE SET username = excluded.username, "
        "full_name = CASE WHEN excluded.full_name <> '' THEN excluded.full_name "
        "ELSE users.full_name END",
        (tg_id, username, full_name, role, status, sid),
    )
    await conn.commit()
    user = await get_user(conn, tg_id)
    assert user is not None  # noqa: S101 - инвариант после upsert
    return user


async def list_users(
    conn: aiosqlite.Connection, *, status: str | None = None, role: str | None = None,
) -> list[User]:
    sid = await _sid(conn)
    sql = "SELECT * FROM users WHERE shop_id = ?"
    args: list[object] = [sid]
    if status:
        sql += " AND status = ?"
        args.append(status)
    if role:
        sql += " AND role = ?"
        args.append(role)
    sql += " ORDER BY id DESC"
    cur = await conn.execute(sql, args)
    return [_row_user(r) for r in await cur.fetchall()]


async def approve_partner(conn: aiosqlite.Connection, user_id: int) -> User:
    sid = await _sid(conn)
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT partner_code FROM users WHERE id = ? AND shop_id = ?", (user_id, sid)
        )
        row = await cur.fetchone()
        if row is None:
            raise RepoError("Пользователь не найден.")
        code = row["partner_code"] or await _free_partner_code(conn)
        await conn.execute(
            "UPDATE users SET status = 'active', partner_code = ?, "
            "approved_at = datetime('now') WHERE id = ? AND shop_id = ?",
            (code, user_id, sid),
        )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # noqa: S101
    return user


async def set_user_status(conn: aiosqlite.Connection, user_id: int, status: str) -> None:
    await conn.execute("UPDATE users SET status = ? WHERE id = ?", (status, user_id))
    await conn.commit()


async def set_rate(conn: aiosqlite.Connection, user_id: int, rate: float) -> None:
    if not 0 <= rate <= 0.9:
        raise RepoError("Ставка должна быть от 0 до 0.9")
    await conn.execute("UPDATE users SET rate = ? WHERE id = ?", (rate, user_id))
    await conn.commit()


async def update_profile(
    conn: aiosqlite.Connection, user_id: int, *, full_name: str = "", phone: str = "", city: str = "",
) -> None:
    await conn.execute(
        "UPDATE users SET full_name = COALESCE(NULLIF(?, ''), full_name), "
        "phone = COALESCE(NULLIF(?, ''), phone), city = COALESCE(NULLIF(?, ''), city) WHERE id = ?",
        (full_name, phone, city, user_id),
    )
    await conn.commit()


# ---------- верификация и работа без выкупа ----------
# «Без выкупа» — порядок движения денег: партнёр получает оплату от покупателя,
# переводит её поставщику, и только потом товар едет. Свои средства не замораживаются.
# Доступ открывается только после подтверждения паспорта администратором.

VERIFICATION_LABELS = {
    "none": "не пройдена",
    "pending": "на проверке",
    "approved": "подтверждена",
    "rejected": "отклонена",
}

# Колонки миграции v7: пишем их только если схема обновлена.
_V7_DOC_COLS = ("passport_photo_id", "passport_video_id", "passport_selfie_id", "verification_note")


async def _has_cols(conn: aiosqlite.Connection, table: str, *columns: str) -> bool:
    cur = await conn.execute(f"PRAGMA table_info({table})")
    have = {row["name"] for row in await cur.fetchall()}
    return all(col in have for col in columns)


async def _has_table(conn: aiosqlite.Connection, table: str) -> bool:
    cur = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    )
    return await cur.fetchone() is not None


async def start_verification(
    conn: aiosqlite.Connection, user_id: int, passport_file_id: str,
    *, photo_id: str = "", video_id: str = "", selfie_id: str = "",
) -> None:
    """Партнёр отправил документы: статус pending, верификации ещё нет.

    Фото обязательно. video_id/selfie_id опциональны. Старая сигнатура
    start_verification(conn, uid, file_id) продолжает работать: photo_id
    по умолчанию берётся из passport_file_id.

    Артефакты v7 (passport_photo_id и др., таблица verification_docs)
    пишутся только если их колонки/таблица уже есть (миграция v7),
    иначе всё работает как раньше — на одном passport_file_id.
    """
    photo = photo_id or passport_file_id
    if not photo:
        raise RepoError("Не приложено фото паспорта.")
    docs: list[tuple[str, str]] = [("photo", photo)]
    if video_id:
        docs.append(("video", video_id))
    if selfie_id:
        docs.append(("selfie", selfie_id))
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT status FROM users WHERE id = ?", (user_id,)
        )
        row = await cur.fetchone()
        if row is None:
            raise RepoError("Пользователь не найден.")
        if row["status"] != "active":
            raise RepoError("Верификация доступна активным партнёрам.")
        if await _has_cols(conn, "users", *_V7_DOC_COLS):
            # passport_file_id дублирует фото: его читают модули до v7.
            await conn.execute(
                "UPDATE users SET passport_file_id = ?, passport_photo_id = ?, "
                "passport_video_id = ?, passport_selfie_id = ?, verification_note = '', "
                "verification_status = 'pending', verified = 0, verified_at = NULL, "
                "no_buyout = 0 WHERE id = ?",
                (photo, photo, video_id, selfie_id, user_id),
            )
        else:
            await conn.execute(
                "UPDATE users SET passport_file_id = ?, verification_status = 'pending', "
                "verified = 0, verified_at = NULL, no_buyout = 0 WHERE id = ?",
                (photo, user_id),
            )
        if await _has_table(conn, "verification_docs"):
            for kind, file_id in docs:
                await conn.execute(
                    "INSERT INTO verification_docs(user_id, kind, file_id) VALUES(?,?,?)",
                    (user_id, kind, file_id),
                )


async def decide_verification(conn: aiosqlite.Connection, user_id: int, approved: bool) -> User:
    """Решение админа. Подтверждение включает безвыкуп; отказ гасит режим."""
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT verification_status FROM users WHERE id = ?", (user_id,)
        )
        row = await cur.fetchone()
        if row is None:
            raise RepoError("Пользователь не найден.")
        if row["verification_status"] != "pending":
            raise RepoError("Нет паспорта, ожидающего проверки.")
        if approved:
            await conn.execute(
                "UPDATE users SET verified = 1, verification_status = 'approved', "
                "verified_at = datetime('now'), no_buyout = 1 WHERE id = ?",
                (user_id,),
            )
        else:
            await conn.execute(
                "UPDATE users SET verified = 0, verification_status = 'rejected', "
                "verified_at = NULL, no_buyout = 0 WHERE id = ?",
                (user_id,),
            )
    user = await get_user_by_id(conn, user_id)
    assert user is not None  # noqa: S101
    return user


async def set_no_buyout(conn: aiosqlite.Connection, user_id: int, enabled: bool) -> None:
    """Ручное включение/выключение режима (только для проверенных партнёров)."""
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT verified FROM users WHERE id = ?", (user_id,)
        )
        row = await cur.fetchone()
        if row is None:
            raise RepoError("Пользователь не найден.")
        if enabled and not row["verified"]:
            raise RepoError("Сначала нужно подтвердить паспорт партнёра.")
        await conn.execute(
            "UPDATE users SET no_buyout = ? WHERE id = ?", (1 if enabled else 0, user_id)
        )


async def pending_verifications(conn: aiosqlite.Connection, limit: int = 20) -> list[User]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM users WHERE verification_status = 'pending' AND shop_id = ? "
        "ORDER BY id DESC LIMIT ?",
        (sid, limit),
    )
    return [_row_user(r) for r in await cur.fetchall()]


# ---------- журнал документов верификации (v7) ----------


async def save_verification_doc(
    conn: aiosqlite.Connection, user_id: int, kind: str, file_id: str,
) -> None:
    """Запись в историю загруженных документов (photo|video|selfie).

    Отдельно от start_verification: нужна, если админ/партнёр прислал файл
    повторно посреди флоу. Транзакцию не открываем — пишем напрямую.
    """
    if kind not in ("photo", "video", "selfie"):
        raise RepoError(f"Неизвестный тип документа: {kind}.")
    if not file_id:
        raise RepoError("Пустой file_id документа.")
    if not await _has_table(conn, "verification_docs"):
        raise RepoError("Журнал документов недоступен: выполните python -m db.migrate_v7.")
    await conn.execute(
        "INSERT INTO verification_docs(user_id, kind, file_id) VALUES(?,?,?)",
        (user_id, kind, file_id),
    )
    await conn.commit()


async def verification_docs(
    conn: aiosqlite.Connection, user_id: int, limit: int = 20,
) -> list[dict]:
    """История документов пользователя (свежие сверху)."""
    if not await _has_table(conn, "verification_docs"):
        return []
    cur = await conn.execute(
        "SELECT id, user_id, kind, file_id, created_at FROM verification_docs "
        "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def set_verification_note(conn: aiosqlite.Connection, user_id: int, note: str) -> None:
    """Комментарий админа к решению по верификации (v7)."""
    if not await _has_cols(conn, "users", "verification_note"):
        return
    await conn.execute(
        "UPDATE users SET verification_note = ? WHERE id = ?", (note, user_id)
    )
    await conn.commit()


async def _free_partner_code(conn: aiosqlite.Connection) -> str:
    for _ in range(50):
        code = "PART-" + "".join(random.choices(string.digits, k=4))  # noqa: S311
        cur = await conn.execute("SELECT 1 FROM users WHERE partner_code = ?", (code,))
        if await cur.fetchone() is None:
            return code
    raise RepoError("Не удалось выдать код партнёра, попробуйте позже.")


async def save_requisites(
    conn: aiosqlite.Connection, user_id: int, bank: str, card: str, holder: str,
) -> None:
    await conn.execute(
        "INSERT INTO requisites(user_id, bank, card_mask, holder) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET bank = excluded.bank, "
        "card_mask = excluded.card_mask, holder = excluded.holder, "
        "updated_at = datetime('now')",
        (user_id, bank, mask_card(card), holder),
    )
    await conn.commit()


async def get_requisites(conn: aiosqlite.Connection, user_id: int) -> dict[str, str] | None:
    cur = await conn.execute("SELECT * FROM requisites WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


def mask_card(card: str) -> str:
    digits = "".join(c for c in card if c.isdigit())
    if len(digits) < 8:
        return "****"
    return f"**** {digits[-4:]}"


# ---------- склад ----------


async def list_products(conn: aiosqlite.Connection) -> list[Product]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM products WHERE deleted_at IS NULL AND shop_id = ? ORDER BY id", (sid,)
    )
    products = {r["id"]: _to_product(r) for r in await cur.fetchall()}
    if not products:
        return []
    cur = await conn.execute(
        "SELECT product_id, size, qty, reserved FROM product_sizes"
    )
    for r in await cur.fetchall():
        p = products.get(r["product_id"])
        if p is None:
            continue
        p.sizes[r["size"]] = int(r["qty"])
        p.reserved[r["size"]] = int(r["reserved"])
    return list(products.values())


async def categories(conn: aiosqlite.Connection) -> list[tuple[str, int]]:
    """[(категория, число позиций)], только с остатком."""
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT COALESCE(NULLIF(p.category, ''), 'Прочее') AS cat, COUNT(*) AS n "
        "FROM products p JOIN product_sizes s ON s.product_id = p.id "
        "WHERE p.deleted_at IS NULL AND p.shop_id = ? AND s.qty - s.reserved > 0 "
        "GROUP BY cat ORDER BY n DESC",
        (sid,),
    )
    return [(r["cat"], int(r["n"])) for r in await cur.fetchall()]


async def by_category(conn: aiosqlite.Connection, category: str) -> list[Product]:
    sid = await _sid(conn)
    sql = "SELECT id FROM products WHERE deleted_at IS NULL AND shop_id = ?"
    args: list[object] = [sid]
    if category and category != "Прочее":
        sql += " AND category = ?"
        args.append(category)
    elif category == "Прочее":
        sql += " AND category = ''"
    sql += " ORDER BY id"
    cur = await conn.execute(sql, args)
    out = []
    for r in await cur.fetchall():
        p = await get_product(conn, int(r["id"]))
        if p is not None and p.total_available > 0:
            out.append(p)
    return out


async def photo_sha(conn: aiosqlite.Connection, product_id: int) -> str:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT photo_sha FROM products WHERE id = ? AND shop_id = ?", (product_id, sid)
    )
    row = await cur.fetchone()
    if row is None:
        return ""
    # Колонка может отсутствовать в базе до миграции v3 — проверяем по keys().
    keys = row.keys()
    return (row["photo_sha"] if "photo_sha" in keys else "") or ""


async def set_photo_sha(conn: aiosqlite.Connection, product_id: int, sha: str) -> None:
    sid = await _sid(conn)
    await conn.execute(
        "UPDATE products SET photo_sha = ? WHERE id = ? AND shop_id = ?", (sha, product_id, sid)
    )
    await conn.commit()


async def set_price(
    conn: aiosqlite.Connection, product_id: int, *, price: float | None = None,
    cost: float | None = None,
) -> None:
    sid = await _sid(conn)
    async with transaction(conn):
        if price is not None:
            await conn.execute(
                "UPDATE products SET price = ? WHERE id = ? AND shop_id = ?", (price, product_id, sid)
            )
        if cost is not None:
            await conn.execute(
                "UPDATE products SET cost = ? WHERE id = ? AND shop_id = ?", (cost, product_id, sid)
            )


async def set_visible(conn: aiosqlite.Connection, product_id: int, visible: bool) -> None:
    """visible=False -> soft-delete (убрать из каталога)."""
    sid = await _sid(conn)
    if visible:
        await conn.execute(
            "UPDATE products SET deleted_at = NULL WHERE id = ? AND shop_id = ?", (product_id, sid)
        )
    else:
        await conn.execute(
            "UPDATE products SET deleted_at = datetime('now') WHERE id = ? AND shop_id = ?",
            (product_id, sid),
        )
        await conn.execute(
            "UPDATE product_sizes SET reserved = 0 WHERE product_id = ? AND shop_id = ?",
            (product_id, sid),
        )
    await conn.commit()


async def get_product(conn: aiosqlite.Connection, product_id: int) -> Product | None:
    """Товар только своего магазина: чужой id -> None (без утечки по id)."""
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM products WHERE id = ? AND shop_id = ?", (product_id, sid)
    )
    row = await cur.fetchone()
    if row is None:
        return None
    p = _to_product(row)
    cur = await conn.execute(
        "SELECT size, qty, reserved FROM product_sizes WHERE product_id = ? AND shop_id = ? "
        "ORDER BY size",
        (product_id, sid),
    )
    for r in await cur.fetchall():
        p.sizes[r["size"]] = int(r["qty"])
        p.reserved[r["size"]] = int(r["reserved"])
    return p


async def find_products(conn: aiosqlite.Connection, query: str, limit: int = 8) -> list[Product]:
    sid = await _sid(conn)
    q = f"%{query.strip()}%"
    cur = await conn.execute(
        "SELECT * FROM products WHERE deleted_at IS NULL AND shop_id = ? "
        "AND (name LIKE ? OR sku LIKE ? OR brand LIKE ?) ORDER BY id LIMIT ?",
        (sid, q, q, q, limit),
    )
    ids = [r["id"] for r in await cur.fetchall()]
    out = []
    for pid in ids:
        p = await get_product(conn, pid)
        if p is not None:
            out.append(p)
    return out


def _opt(row: aiosqlite.Row, key: str) -> str:
    """Значение колонки или '' — для баз, созданных до миграции."""
    try:
        return row[key] or ""
    except (IndexError, KeyError):
        return ""


def _to_product(r: aiosqlite.Row) -> Product:
    return Product(
        id=r["id"], sku=r["sku"], name=r["name"], brand=r["brand"],
        price=float(r["price"]), cost=float(r["cost"]),
        category=(_opt(r, "category")),
    )


async def upsert_product(
    conn: aiosqlite.Connection, sku: str, name: str, brand: str, price: float, cost: float, sizes: dict[str, int],
) -> int:
    """Создаёт товар или обновляет цены/название и выставляет остатки."""
    sid = await _sid(conn)
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT id FROM products WHERE sku = ? AND deleted_at IS NULL AND shop_id = ?",
            (sku, sid),
        )
        row = await cur.fetchone()
        if row:
            pid = row["id"]
            await conn.execute(
                "UPDATE products SET name = ?, brand = ?, price = ?, cost = ? "
                "WHERE id = ? AND shop_id = ?",
                (name, brand, price, cost, pid, sid),
            )
        else:
            cur = await conn.execute(
                "INSERT INTO products(sku, name, brand, price, cost, shop_id) "
                "VALUES(?,?,?,?,?,?)",
                (sku, name, brand, price, cost, sid),
            )
            pid = int(cur.lastrowid or 0)
        await conn.execute(
            "DELETE FROM product_sizes WHERE product_id = ? AND shop_id = ?", (pid, sid)
        )
        for size, qty in sizes.items():
            await conn.execute(
                "INSERT INTO product_sizes(product_id, size, qty, shop_id) VALUES(?,?,?,?)",
                (pid, size, qty, sid),
            )
            await conn.execute(
                "INSERT INTO stock_moves(product_id, size, delta, kind, note, shop_id) "
                "VALUES(?,?,?,'manual','поставка',?)",
                (pid, size, qty, sid),
            )
    return pid


async def add_stock(
    conn: aiosqlite.Connection, product_id: int, size: str, delta: int, actor_id: int,
) -> int:
    """Приход/правка остатка. delta может быть отрицательным (списание)."""
    sid = await _sid(conn)
    # Чужой товар: тот же текст, что и «нет размера», без утечки по id.
    cur = await conn.execute(
        "SELECT 1 FROM products WHERE id = ? AND shop_id = ?", (product_id, sid)
    )
    if await cur.fetchone() is None:
        raise RepoError(f"Товар #{product_id} не найден.")
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT qty FROM product_sizes WHERE product_id = ? AND size = ? AND shop_id = ?",
            (product_id, size, sid),
        )
        row = await cur.fetchone()
        qty = int(row["qty"]) if row else 0
        new_qty = qty + delta
        if new_qty < 0:
            raise RepoError(f"Остаток не может быть отрицательным (сейчас {qty}).")
        if row:
            await conn.execute(
                "UPDATE product_sizes SET qty = ? WHERE product_id = ? AND size = ? AND shop_id = ?",
                (new_qty, product_id, size, sid),
            )
        else:
            await conn.execute(
                "INSERT INTO product_sizes(product_id, size, qty, shop_id) VALUES(?,?,?,?)",
                (product_id, size, new_qty, sid),
            )
        await conn.execute(
            "INSERT INTO stock_moves(product_id, size, delta, kind, actor_id, note, shop_id) "
            "VALUES(?,?,?,'manual',?,'правка склада',?)",
            (product_id, size, delta, actor_id, sid),
        )
    return new_qty


async def reserve(conn: aiosqlite.Connection, product_id: int, size: str, qty: int) -> None:
    """Резерв внутри уже открытой транзакции. Бросает RepoError, если не хватает."""
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT qty, reserved FROM product_sizes "
        "WHERE product_id = ? AND size = ? AND shop_id = ?",
        (product_id, size, sid),
    )
    row = await cur.fetchone()
    have = int(row["qty"]) if row else 0
    res = int(row["reserved"]) if row else 0
    if have - res < qty:
        raise RepoError(f"Не хватает на складе: доступно {have - res}, нужно {qty}.")
    await conn.execute(
        "UPDATE product_sizes SET reserved = reserved + ? "
        "WHERE product_id = ? AND size = ? AND shop_id = ?",
        (qty, product_id, size, sid),
    )


async def release(conn: aiosqlite.Connection, product_id: int, size: str, qty: int) -> None:
    sid = await _sid(conn)
    await conn.execute(
        "UPDATE product_sizes SET reserved = MAX(reserved - ?, 0) "
        "WHERE product_id = ? AND size = ? AND shop_id = ?",
        (qty, product_id, size, sid),
    )


async def commit_stock(
    conn: aiosqlite.Connection, product_id: int, size: str, qty: int, order_id: int, actor_id: int,
) -> None:
    """Отгрузка: списывает и остаток, и резерв."""
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT qty, reserved FROM product_sizes "
        "WHERE product_id = ? AND size = ? AND shop_id = ?",
        (product_id, size, sid),
    )
    row = await cur.fetchone()
    if row is None or int(row["qty"]) < qty:
        raise RepoError("Товар исчез со склада до отгрузки.")
    await conn.execute(
        "UPDATE product_sizes SET qty = qty - ?, reserved = MAX(reserved - ?, 0) "
        "WHERE product_id = ? AND size = ? AND shop_id = ?",
        (qty, qty, product_id, size, sid),
    )
    await conn.execute(
        "INSERT INTO stock_moves(product_id, size, delta, reserved, kind, order_id, actor_id, shop_id) "
        "VALUES(?,?,?,?, 'ship', ?, ?, ?)",
        (product_id, size, -qty, -qty, order_id, actor_id, sid),
    )


async def stock_moves(conn: aiosqlite.Connection, limit: int = 20) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT m.*, p.sku, p.name FROM stock_moves m JOIN products p ON p.id = m.product_id "
        "WHERE m.shop_id = ? ORDER BY m.id DESC LIMIT ?",
        (sid, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def stock_report(conn: aiosqlite.Connection) -> dict:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT COALESCE(SUM(s.qty),0) AS qty, COALESCE(SUM(s.reserved),0) AS res, "
        "COALESCE(SUM(s.qty * p.price),0) AS value "
        "FROM product_sizes s LEFT JOIN products p ON p.id = s.product_id "
        "WHERE s.shop_id = ?",
        (sid,),
    )
    r = await cur.fetchone()
    cur = await conn.execute(
        "SELECT COUNT(*) AS n FROM product_sizes WHERE qty - reserved <= 0 AND shop_id = ?",
        (sid,),
    )
    out_of_stock = int((await cur.fetchone())["n"])
    return {
        "qty": int(r["qty"]), "reserved": int(r["res"]),
        "value": float(r["value"]), "out_of_stock": out_of_stock,
    }


async def low_stock(conn: aiosqlite.Connection, threshold: int) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT p.sku, p.name, s.size, s.qty, s.reserved FROM product_sizes s "
        "JOIN products p ON p.id = s.product_id "
        "WHERE p.deleted_at IS NULL AND s.shop_id = ? AND s.qty - s.reserved <= ? ORDER BY s.qty",
        (sid, threshold),
    )
    return [dict(r) for r in await cur.fetchall()]


# ---------- размеры ----------


async def size_chart(conn: aiosqlite.Connection, brand: str = "") -> list[dict]:
    cur = await conn.execute(
        "SELECT * FROM size_chart WHERE brand = '' OR brand = ? ORDER BY height_min",
        (brand,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def seed_size_chart(conn: aiosqlite.Connection) -> None:
    cur = await conn.execute("SELECT COUNT(*) AS n FROM size_chart")
    if int((await cur.fetchone())["n"]) > 0:
        return
    rows = [
        ("XS", 150, 162, 40, 52),
        ("S", 160, 170, 50, 62),
        ("M", 168, 178, 58, 74),
        ("L", 175, 184, 70, 86),
        ("XL", 180, 190, 80, 96),
        ("XXL", 186, 198, 92, 112),
        ("3XL", 194, 210, 105, 130),
    ]
    await conn.executemany(
        "INSERT INTO size_chart(brand, size, height_min, height_max, weight_min, weight_max) "
        "VALUES('',?,?,?,?,?)",
        [(s, h1, h2, w1, w2) for s, h1, h2, w1, w2 in rows],
    )
    await conn.commit()


# ---------- заказы ----------


async def next_order_number(conn: aiosqlite.Connection) -> str:
    """Номер заказа магазина: MAX(id) + 1 по всей базе.

    Последовательность берём ГЛОБАЛЬНУЮ (не по магазину): номер оптимистичен,
    максимум id отсекает конкурирующие вставки, а уникальность держит индекс
    ``ux_orders_shop_number`` (v21). Номеров между магазинами не пересекаем —
    поиск заказа по номеру (``/qr ORD-00001``) без магазина остаётся однозначным.
    """
    cur = await conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM orders")
    n = int((await cur.fetchone())["n"])
    return f"ORD-{n:05d}"


async def create_order(
    conn: aiosqlite.Connection,
    partner_id: int,
    items: list[tuple[int, str, int]],
    customer: dict[str, str],
    payment: dict[str, str],
    *,
    number: str | None = None,
    status: str = "created",
    payment_status: str | None = None,
) -> Order:
    """Создаёт заказ, резервирует склад. Атомарно: всё или ничего.

    payment_status: если не задан — 'paid' при оплаченной сумме, иначе 'unpaid'.
    Партнёру с подтверждённой верификацией заказ всегда идёт без выкупа: 'unpaid'.
    """
    if not items:
        raise RepoError("В заказе нет позиций.")
    sid = await _sid(conn)
    partner = await get_user_by_id(conn, partner_id)
    if partner is None:
        raise RepoError("Пользователь не найден.")
    without_buyout = partner.no_buyout
    if payment_status is None:
        paid_upfront = float(payment.get("amount", 0) or 0)
        payment_status = "paid" if paid_upfront and not without_buyout else "unpaid"
    elif without_buyout:
        payment_status = "unpaid"
    async with transaction(conn):
        num = number or await next_order_number(conn)
        cur = await conn.execute("SELECT 1 FROM orders WHERE number = ?", (num,))
        if await cur.fetchone():
            raise RepoError(f"Заказ {num} уже существует — один номер, один заказ.")
        total = 0.0
        prices: list[tuple[int, str, int, float]] = []
        for pid, size, qty in items:
            cur = await conn.execute(
                "SELECT price, deleted_at FROM products WHERE id = ? AND shop_id = ?", (pid, sid)
            )
            row = await cur.fetchone()
            if row is None or row["deleted_at"] is not None:
                raise RepoError("Товар не найден.")
            price = float(row["price"])
            await reserve(conn, pid, size, qty)
            prices.append((pid, size, qty, price))
            total += price * qty
        cur = await conn.execute(
            "INSERT INTO orders(number, partner_id, status, payment_status, pay_method, "
            "pay_amount, total, customer_name, customer_phone, address, shop_id) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                num, partner_id, status, payment_status, payment.get("method", ""),
                float(payment.get("amount", 0) or 0), total,
                customer.get("name", ""), customer.get("phone", ""), customer.get("address", ""),
                sid,
            ),
        )
        oid = int(cur.lastrowid or 0)
        for pid, size, qty, price in prices:
            await conn.execute(
                "INSERT INTO order_items(order_id, product_id, size, qty, price, shop_id) "
                "VALUES(?,?,?,?,?,?)",
                (oid, pid, size, qty, price, sid),
            )
            await conn.execute(
                "INSERT INTO stock_moves(product_id, size, delta, reserved, kind, order_id, shop_id) "
                "VALUES(?,?,0,?,'reserve',?,?)",
                (pid, size, qty, oid, sid),
            )
        await conn.execute(
            "INSERT INTO order_events(order_id, actor_id, from_status, to_status, note, shop_id) "
            "VALUES(?,?,'','created',?,?)",
            (oid, partner_id, "заказ создан", sid),
        )
    order = await get_order(conn, oid)
    assert order is not None  # noqa: S101
    return order


async def get_order(conn: aiosqlite.Connection, order_id: int) -> Order | None:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT o.*, u.username AS partner_username FROM orders o "
        "JOIN users u ON u.id = o.partner_id WHERE o.id = ? AND o.shop_id = ?",
        (order_id, sid),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    order = _row_order(row)
    cur = await conn.execute(
        "SELECT product_id, size, qty, price FROM order_items "
        "WHERE order_id = ? AND shop_id = ? ORDER BY id",
        (order_id, sid),
    )
    order.items = [
        (r["product_id"], r["size"], int(r["qty"]), float(r["price"]))
        for r in await cur.fetchall()
    ]
    return order


async def get_order_by_number(conn: aiosqlite.Connection, number: str) -> Order | None:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT id FROM orders WHERE number = ? AND shop_id = ?",
        (number.strip(), sid),
    )
    row = await cur.fetchone()
    return await get_order(conn, int(row["id"])) if row else None


def _row_order(r: aiosqlite.Row) -> Order:
    keys = r.keys()
    return Order(
        id=r["id"], number=r["number"], partner_id=r["partner_id"],
        status=r["status"], payment_status=r["payment_status"], total=float(r["total"]),
        customer_name=r["customer_name"], customer_phone=r["customer_phone"],
        address=r["address"], pay_method=r["pay_method"], pay_amount=float(r["pay_amount"]),
        track_no=r["track_no"], created_at=r["created_at"],
        partner_username=r["partner_username"] if "partner_username" in keys else "",
    )


async def list_orders(
    conn: aiosqlite.Connection, *, partner_id: int | None = None,
    status: str | None = None, limit: int = 10,
) -> list[Order]:
    sid = await _sid(conn)
    sql = (
        "SELECT o.*, u.username AS partner_username FROM orders o "
        "JOIN users u ON u.id = o.partner_id WHERE o.shop_id = ?"
    )
    args: list[object] = [sid]
    if partner_id is not None:
        sql += " AND o.partner_id = ?"
        args.append(partner_id)
    if status:
        sql += " AND o.status = ?"
        args.append(status)
    sql += " ORDER BY o.id DESC LIMIT ?"
    args.append(limit)
    cur = await conn.execute(sql, args)
    return [_row_order(r) for r in await cur.fetchall()]


async def transition(
    conn: aiosqlite.Connection, order_id: int, to_status: str, actor_id: int,
    *, note: str = "", track_no: str = "",
) -> tuple[Order, Order]:
    """Смена статуса с побочными эффектами. Возвращает (до, после)."""
    sid = await _sid(conn)
    before = await get_order(conn, order_id)
    if before is None:
        raise RepoError("Заказ не найден.")
    allowed = ALLOWED_TRANSITIONS.get(before.status, ())
    if to_status not in allowed:
        raise RepoError(f"Из «{PARTNER_STATUS_LABELS[before.status]}» нельзя перейти в этот статус.")
    if before.status == to_status:
        raise RepoError("Заказ уже в этом статусе.")

    async with transaction(conn):
        if to_status in ("cancelled", "returned"):
            for pid, size, qty, _ in before.items:
                await release(conn, pid, size, qty)
                if to_status == "returned":
                    await conn.execute(
                        "UPDATE product_sizes SET qty = qty + ? "
                        "WHERE product_id = ? AND size = ? AND shop_id = ?",
                        (qty, pid, size, sid),
                    )
                await conn.execute(
                    "INSERT INTO stock_moves(product_id, size, delta, reserved, kind, order_id, "
                    "actor_id, shop_id) VALUES(?,?,?,?,?,?,?,?)",
                    (pid, size, 0 if to_status == "cancelled" else qty,
                     -qty, "release" if to_status == "cancelled" else "return", order_id, actor_id, sid),
                )
        elif to_status == "shipped":
            for pid, size, qty, _ in before.items:
                await commit_stock(conn, pid, size, qty, order_id, actor_id)
        elif to_status == "delivered":
            await _accrue(conn, before)

        updates = "status = ?, track_no = CASE WHEN ? <> '' THEN ? ELSE track_no END"
        args: list[object] = [to_status, track_no, track_no]
        if to_status in ("closed", "cancelled", "returned"):
            updates += ", closed_at = datetime('now')"
        if to_status == "cancelled":
            updates += ", payment_status = 'refunded'"
        args.append(order_id)
        args.append(sid)
        await conn.execute(f"UPDATE orders SET {updates} WHERE id = ? AND shop_id = ?", args)
        await conn.execute(
            "INSERT INTO order_events(order_id, actor_id, from_status, to_status, note, shop_id) "
            "VALUES(?,?,?,?,?,?)",
            (order_id, actor_id, before.status, to_status, note, sid),
        )
    after = await get_order(conn, order_id)
    assert after is not None  # noqa: S101
    return before, after


async def _accrue(conn: aiosqlite.Connection, order: Order) -> None:
    """Начисление партнёру при доставке. Идемпотентно по order_id."""
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT 1 FROM ledger WHERE order_id = ? AND kind = 'accrue' AND shop_id = ?",
        (order.id, sid),
    )
    if await cur.fetchone():
        return
    cur = await conn.execute("SELECT rate FROM users WHERE id = ?", (order.partner_id,))
    rate = float((await cur.fetchone())["rate"])
    amount = round(order.total * rate, 2)
    if amount <= 0:
        return
    await conn.execute(
        "INSERT INTO ledger(user_id, order_id, delta, kind, note, shop_id) VALUES(?,?,?,?,?,?)",
        (order.partner_id, order.id, amount, "accrue", f"вознаграждение {rate:.0%}", sid),
    )


async def set_payment(
    conn: aiosqlite.Connection, order_id: int, *, status: str, method: str = "",
    amount: float | None = None, proof_file_id: str = "",
) -> None:
    sid = await _sid(conn)
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT total FROM orders WHERE id = ? AND shop_id = ?", (order_id, sid)
        )
        row = await cur.fetchone()
        if row is None:
            raise RepoError("Заказ не найден.")
        await conn.execute(
            "UPDATE orders SET payment_status = ?, pay_method = CASE WHEN ? <> '' THEN ? "
            "ELSE pay_method END, pay_amount = ? WHERE id = ? AND shop_id = ?",
            (status, method, method, amount if amount is not None else float(row["total"]),
             order_id, sid),
        )
        if proof_file_id:
            await conn.execute(
                "INSERT INTO attachments(order_id, kind, file_id, shop_id) VALUES(?,'payproof',?,?)",
                (order_id, proof_file_id, sid),
            )
        # событие пишем внутри той же транзакции (log_event делает commit — не используем)
        await conn.execute(
            "INSERT INTO order_events(order_id, actor_id, to_status, note, shop_id) "
            "VALUES(?,?,?,?,?)",
            (order_id, None, status, "оплата", sid),
        )


async def log_event(
    conn: aiosqlite.Connection, order_id: int, actor_id: int | None, note: str, status: str = "",
) -> None:
    sid = await _sid(conn)
    await conn.execute(
        "INSERT INTO order_events(order_id, actor_id, to_status, note, shop_id) "
        "VALUES(?,?,?,?,?)",
        (order_id, actor_id, status, note, sid),
    )
    await conn.commit()


async def order_events(conn: aiosqlite.Connection, order_id: int) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM order_events WHERE order_id = ? AND shop_id = ? ORDER BY id",
        (order_id, sid),
    )
    return [dict(r) for r in await cur.fetchall()]


# ---------- вложения и антифрод ----------


async def add_attachment(
    conn: aiosqlite.Connection, order_id: int, kind: str, file_id: str,
    *, file_sha: str = "", ocr_text: str = "",
) -> None:
    sid = await _sid(conn)
    try:
        await conn.execute(
            "INSERT INTO attachments(order_id, kind, file_id, file_sha, ocr_text, shop_id) "
            "VALUES(?,?,?,?,?,?)",
            (order_id, kind, file_id, file_sha, ocr_text, sid),
        )
        await conn.commit()
    except aiosqlite.IntegrityError as exc:
        # без отката соединение остаётся «в транзакции» и роняет следующие записи
        await conn.rollback()
        raise RepoError(f"Штрихкод {ocr_text} уже был прикреплён к другому заказу.") from exc
    except Exception:
        await conn.rollback()
        raise


async def find_barcode(conn: aiosqlite.Connection, ocr_text: str) -> dict | None:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT a.*, o.number FROM attachments a JOIN orders o ON o.id = a.order_id "
        "WHERE a.kind = 'barcode' AND a.ocr_text = ? AND a.shop_id = ?",
        (ocr_text.strip(), sid),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def attachments(conn: aiosqlite.Connection, order_id: int) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM attachments WHERE order_id = ? AND shop_id = ? ORDER BY id",
        (order_id, sid),
    )
    return [dict(r) for r in await cur.fetchall()]


# ---------- деньги ----------


async def balance(conn: aiosqlite.Connection, user_id: int) -> dict[str, float]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN kind IN ('accrue', 'referral') THEN delta ELSE 0 END),0) AS accrued, "
        "COALESCE(SUM(CASE WHEN kind IN ('withdraw','reverse','adjust') THEN delta ELSE 0 END),0) AS minus "
        "FROM ledger WHERE user_id = ? AND shop_id = ?",
        (user_id, sid),
    )
    r = await cur.fetchone()
    accrued = float(r["accrued"])
    minus = float(r["minus"])  # отрицательные
    cur = await conn.execute(
        "SELECT COALESCE(SUM(amount),0) AS pending FROM withdrawals "
        "WHERE user_id = ? AND status IN ('requested','approved') AND shop_id = ?",
        (user_id, sid),
    )
    pending = float((await cur.fetchone())["pending"])
    cur = await conn.execute(
        "SELECT COALESCE(SUM(amount),0) AS paid FROM withdrawals "
        "WHERE user_id = ? AND status='paid' AND shop_id = ?",
        (user_id, sid),
    )
    paid = float((await cur.fetchone())["paid"])
    available = round(accrued + minus - pending, 2)
    return {
        "accrued": round(accrued, 2),
        "paid": round(paid, 2),
        "pending": round(pending, 2),
        "available": available,
        "total": round(accrued + minus, 2),
    }


async def ledger(conn: aiosqlite.Connection, user_id: int, limit: int = 15) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT l.*, o.number FROM ledger l LEFT JOIN orders o ON o.id = l.order_id "
        "WHERE l.user_id = ? AND l.shop_id = ? ORDER BY l.id DESC LIMIT ?",
        (user_id, sid, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def request_withdrawal(
    conn: aiosqlite.Connection, user_id: int, amount: float, *, min_amount: float = 100,
) -> int:
    if amount < min_amount:
        raise RepoError(f"Минимальная сумма вывода — {min_amount:,.0f} ₽.".replace(",", " "))
    sid = await _sid(conn)
    bal = await balance(conn, user_id)
    if amount > bal["available"]:
        raise RepoError(f"Доступно к выводу только {bal['available']:,.2f} ₽.".replace(",", " "))
    async with transaction(conn):
        cur = await conn.execute(
            "INSERT INTO withdrawals(user_id, amount, shop_id) VALUES(?,?,?)", (user_id, amount, sid)
        )
    return int(cur.lastrowid or 0)


async def list_withdrawals(
    conn: aiosqlite.Connection, *, status: str | None = None, user_id: int | None = None,
    limit: int = 10,
) -> list[dict]:
    sid = await _sid(conn)
    sql = (
        "SELECT w.*, u.username, u.full_name FROM withdrawals w "
        "JOIN users u ON u.id = w.user_id WHERE w.shop_id = ?"
    )
    args: list[object] = [sid]
    if status:
        sql += " AND w.status = ?"
        args.append(status)
    if user_id is not None:
        sql += " AND w.user_id = ?"
        args.append(user_id)
    sql += " ORDER BY w.id DESC LIMIT ?"
    args.append(limit)
    cur = await conn.execute(sql, args)
    return [dict(r) for r in await cur.fetchall()]


async def resolve_withdrawal(
    conn: aiosqlite.Connection, wid: int, status: str, *, proof_file_id: str = "",
) -> dict:
    if status not in ("approved", "paid", "rejected"):
        raise RepoError("Неизвестный статус выплаты.")
    sid = await _sid(conn)
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT * FROM withdrawals WHERE id = ? AND shop_id = ?", (wid, sid)
        )
        row = await cur.fetchone()
        if row is None:
            raise RepoError("Заявка не найдена.")
        current = row["status"]
        if status == "approved" and current != "requested":
            raise RepoError("Одобрить можно только новую заявку.")
        if status == "paid" and current not in ("requested", "approved"):
            raise RepoError("Выплатить можно только запрошенную или одобренную заявку.")
        await conn.execute(
            "UPDATE withdrawals SET status = ?, proof_file_id = CASE WHEN ? <> '' THEN ? "
            "ELSE proof_file_id END WHERE id = ? AND shop_id = ?",
            (status, proof_file_id, proof_file_id, wid, sid),
        )
        if status == "paid":
            await conn.execute(
                "INSERT INTO ledger(user_id, delta, kind, note, shop_id) VALUES(?,?, 'withdraw', ?, ?)",
                (row["user_id"], -float(row["amount"]), f"выплата #{wid}", sid),
            )
        if status == "rejected":
            await conn.execute(
                "INSERT INTO ledger(user_id, delta, kind, note, shop_id) VALUES(?,0,'adjust',?,?)",
                (row["user_id"], f"заявка #{wid} отклонена", sid),
            )
    out = await conn.execute(
        "SELECT * FROM withdrawals WHERE id = ? AND shop_id = ?", (wid, sid)
    )
    return dict(await out.fetchone())


# ---------- отчёты ----------


async def stats(conn: aiosqlite.Connection, partner_id: int | None = None) -> dict:
    sid = await _sid(conn)
    where = "WHERE shop_id = ?"
    args: list[object] = [sid]
    if partner_id is not None:
        where += " AND partner_id = ?"
        args.append(partner_id)
    cur = await conn.execute(
        f"SELECT COUNT(*) AS n, COALESCE(SUM(total),0) AS sum FROM orders {where}", args
    )
    r = await cur.fetchone()
    cur = await conn.execute(
        f"SELECT COUNT(*) AS n, COALESCE(SUM(total),0) AS sum FROM orders {where} "
        "AND date(created_at) = date('now')",
        args,
    )
    today = await cur.fetchone()
    cur = await conn.execute(
        f"SELECT status, COUNT(*) AS n FROM orders {where} GROUP BY status", args
    )
    by_status = {r["status"]: int(r["n"]) for r in await cur.fetchall()}
    total = int(r["n"])
    cancelled = by_status.get("cancelled", 0)
    return {
        "orders": total,
        "sum": float(r["sum"]),
        "today_orders": int(today["n"]),
        "today_sum": float(today["sum"]),
        "by_status": by_status,
        "cancel_rate": round(cancelled / total * 100, 1) if total else 0.0,
        "avg_check": round(float(r["sum"]) / total, 2) if total else 0.0,
    }


async def export_rows(conn: aiosqlite.Connection) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT o.number, o.status, o.payment_status, o.total, o.customer_name, "
        "o.customer_phone, o.address, o.created_at, u.username AS partner, "
        "GROUP_CONCAT(p.sku || ' ' || i.size || ' x' || i.qty, ' | ') AS items "
        "FROM orders o JOIN users u ON u.id = o.partner_id "
        "JOIN order_items i ON i.order_id = o.id JOIN products p ON p.id = i.product_id "
        "WHERE o.shop_id = ? "
        "GROUP BY o.id ORDER BY o.id",
        (sid,),
    )
    return [dict(r) for r in await cur.fetchall()]


BASE_CATALOG = [
    ("1001", "Анорак ветрозащитный", "NORTHLINE", "Одежда", 8900, 4200, {"S": 4, "M": 6, "L": 5, "XL": 3}),
    ("1002", "Худи оверсайз", "GREY ROOM", "Одежда", 5400, 2400, {"M": 8, "L": 7, "XL": 4}),
    ("1003", "Кроссовки беговые", "RUNDA", "Бег", 11900, 6100, {"41": 3, "42": 5, "43": 2}),
    ("1004", "Джинсы прямые", "DENIM CO", "Одежда", 6900, 3100, {"32": 4, "34": 6, "36": 3}),
    ("1005", "Бомбер стёганый", "NORTHLINE", "Одежда", 9400, 4600, {"M": 2, "L": 4, "XL": 1}),
]


async def seed_catalog(conn: aiosqlite.Connection, *, full: bool = False) -> int:
    """Базовый каталог; full=True — полный демо-каталог обуви (demo_catalog.py)."""
    cur = await conn.execute("SELECT COUNT(*) AS n FROM products WHERE deleted_at IS NULL")
    if int((await cur.fetchone())["n"]) > 0:
        return 0
    items = list(BASE_CATALOG)
    if full:
        from demo_catalog import CATALOG

        items = [*items, *[(sku, name, brand, cat, price, cost, sizes)
                           for sku, name, brand, cat, price, cost, sizes in CATALOG]]
    for sku, name, brand, cat, price, cost, sizes in items:
        pid = await upsert_product(conn, sku, name, brand, price, cost, sizes)
        await conn.execute("UPDATE products SET category = ? WHERE id = ?", (cat, pid))
    await conn.commit()
    return len(items)
    return 0


# ---------- обращения к ассистенту ----------


async def create_ticket(
    conn: aiosqlite.Connection, *, user_id: int, username: str, name: str, body: str,
) -> dict:
    sid = await _sid(conn)
    async with transaction(conn):
        cur = await conn.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 AS n FROM tickets WHERE shop_id = ?", (sid,)
        )
        number = int((await cur.fetchone())["n"])
        cur = await conn.execute(
            "INSERT INTO tickets(number, user_id, body, shop_id) VALUES(?,?,?,?)",
            (number, user_id, body, sid),
        )
        tid = int(cur.lastrowid or 0)
    cur = await conn.execute(
        "SELECT t.*, u.tg_id, u.username FROM tickets t JOIN users u ON u.id = t.user_id "
        "WHERE t.id = ?",
        (tid,),
    )
    row = await cur.fetchone()
    out = dict(row)
    out["name"] = name
    return out


async def get_ticket(conn: aiosqlite.Connection, number: int) -> dict | None:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT t.*, u.tg_id, u.username FROM tickets t JOIN users u ON u.id = t.user_id "
        "WHERE t.number = ? AND t.shop_id = ?",
        (number, sid),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def answer_ticket(
    conn: aiosqlite.Connection, number: int, answer: str, *, answered_by: int = 0,
) -> None:
    async with transaction(conn):
        await conn.execute(
            "UPDATE tickets SET answer = ?, status = 'answered', answered_by = ?, "
            "answered_at = datetime('now') WHERE number = ?",
            (answer, answered_by, number),
        )


async def open_tickets(conn: aiosqlite.Connection, limit: int = 15) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT t.*, u.tg_id, u.username FROM tickets t JOIN users u ON u.id = t.user_id "
        "WHERE t.status = 'open' AND t.shop_id = ? ORDER BY t.id DESC LIMIT ?",
        (sid, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def my_tickets(conn: aiosqlite.Connection, user_id: int, limit: int = 10) -> list[dict]:
    sid = await _sid(conn)
    cur = await conn.execute(
        "SELECT * FROM tickets WHERE user_id = ? AND shop_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, sid, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


# ---------- лицензия ----------


async def save_license(conn: aiosqlite.Connection, key: str) -> None:
    await set_setting(conn, "license_key", key.strip())


async def load_license(conn: aiosqlite.Connection) -> str:
    return await get_setting(conn, "license_key") or ""


# ---------- действия партнёра по заказу (без Telegram) ----------


async def cancel_by_partner(
    conn: aiosqlite.Connection, order_id: int, user_id: int, *, note: str = "",
) -> Order:
    """Отмена заказа владельцем. Разрешено только из статуса «created»."""
    order = await get_order(conn, order_id)
    if order is None:
        raise RepoError("Заказ не найден.")
    if order.partner_id != user_id:
        raise RepoError("Это чужой заказ — отменить нельзя.")
    if order.status != "created":
        label = PARTNER_STATUS_LABELS.get(order.status, order.status)
        raise RepoError(f"Отменить можно только новый заказ «К отправке», сейчас — «{label}».")
    _before, after = await transition(
        conn, order_id, "cancelled", user_id, note=note or "отменён партнёром",
    )
    return after


async def repeat_order_items(
    conn: aiosqlite.Connection, order_id: int, user_id: int,
) -> list[tuple[int, str, int]]:
    """Позиции старого заказа для повтора. Проверяет владельца и наличие с учётом резервов.

    Возвращает [(product_id, size, qty)] — формат, который принимает create_order.
    """
    order = await get_order(conn, order_id)
    if order is None:
        raise RepoError("Заказ не найден.")
    if order.partner_id != user_id:
        raise RepoError("Это чужой заказ.")
    if not order.items:
        raise RepoError("В заказе нет позиций — повторить нечего.")
    out: list[tuple[int, str, int]] = []
    missing: list[str] = []
    for pid, size, qty, _price in order.items:
        product = await get_product(conn, pid)
        if product is None:
            missing.append(f"#{pid} исчез из каталога")
            continue
        avail = product.available.get(size, 0)
        if avail < qty:
            missing.append(f"{product.name} · {size}: есть {avail}, нужно {qty}")
            continue
        out.append((pid, size, qty))
    if missing:
        raise RepoError("Нет в наличии: " + "; ".join(missing))
    return out


def merge_cart_item(
    items: list, product_id: int, size: str, qty: int, price: float,
) -> list:
    """Добавляет позицию в корзину; совпадающую (товар+размер) — суммирует количество.

    items — список [pid, size, qty, price]. Возвращает новый список, вход не меняет.
    """
    merged = [list(i) for i in items]
    for row in merged:
        if int(row[0]) == int(product_id) and str(row[1]) == str(size):
            row[2] = int(row[2]) + int(qty)
            return merged
    merged.append([int(product_id), str(size), int(qty), float(price)])
    return merged


def cart_total(items: list) -> float:
    return sum(float(price) * int(qty) for _pid, _size, qty, price in [tuple(i) for i in items])


# ---------- v9: промокод и доставка в заказе ----------


@dataclass
class OrderExtras:
    promo_code: str = ""
    discount: float = 0.0
    delivery_method: str = ""
    delivery_cost: float = 0.0


async def set_order_extras(
    conn: aiosqlite.Connection,
    order_id: int,
    *,
    promo_code: str = "",
    discount: float = 0.0,
    delivery_method: str = "",
    delivery_cost: float = 0.0,
) -> OrderExtras:
    """Проставляет промокод/скидку/доставку у заказа. Не трогает total.

    Отдельная функция, чтобы create_order остался нетронутым: extras пишем
    сразу после создания заказа (колонки из db/migrate_v9.py).
    """
    async with transaction(conn):
        cur = await conn.execute("SELECT 1 FROM orders WHERE id = ?", (order_id,))
        if await cur.fetchone() is None:
            raise RepoError("Заказ не найден.")
        await conn.execute(
            "UPDATE orders SET promo_code = ?, discount = ?, delivery_method = ?, "
            "delivery_cost = ? WHERE id = ?",
            (
                (promo_code or "").strip().upper(), float(discount or 0),
                (delivery_method or "").strip(), float(delivery_cost or 0), order_id,
            ),
        )
    return OrderExtras(
        promo_code=(promo_code or "").strip().upper(), discount=float(discount or 0),
        delivery_method=(delivery_method or "").strip(), delivery_cost=float(delivery_cost or 0),
    )


async def get_order_extras(conn: aiosqlite.Connection, order_id: int) -> OrderExtras | None:
    """Промокод/доставка заказа или None, если заказ не найден (или нет колонок)."""
    try:
        cur = await conn.execute(
            "SELECT promo_code, discount, delivery_method, delivery_cost "
            "FROM orders WHERE id = ?",
            (order_id,),
        )
    except aiosqlite.OperationalError:
        return None
    row = await cur.fetchone()
    if row is None:
        return None
    keys = row.keys()
    return OrderExtras(
        promo_code=_opt(row, "promo_code"),
        discount=float(row["discount"] or 0) if "discount" in keys else 0.0,
        delivery_method=_opt(row, "delivery_method"),
        delivery_cost=float(row["delivery_cost"] or 0) if "delivery_cost" in keys else 0.0,
    )


def order_grand_total(order: Order, extras: OrderExtras | None) -> float:
    """Итог к оплате: сумма позиций + доставка − скидка (не ниже нуля)."""
    extras = extras or OrderExtras()
    return round(max(0.0, float(order.total) + extras.delivery_cost - extras.discount), 2)


async def add_bonus(
    conn: aiosqlite.Connection, user_id: int, amount: float, *,
    kind: str = "referral", note: str = "", once_key: str | None = None,
) -> bool:
    """Начисляет бонус в ledger (kind='referral'). True — записано, False — нечего/повтор.

    ``once_key`` (например, ``referral:42``) даёт идемпотентность: при повторе
    с тем же ключом вторая запись не создаётся (note = once_key в пределах kind).
    Не бросает бизнес-ошибок — вызывается из хуков заказа.
    """
    amount = round(float(amount), 2)
    if amount <= 0:
        return False
    sid = await _sid(conn)
    async with transaction(conn):
        if once_key:
            cur = await conn.execute(
                "SELECT 1 FROM ledger WHERE kind = ? AND note = ? AND shop_id = ?",
                (kind, once_key, sid),
            )
            if await cur.fetchone():
                return False
        cur = await conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,))
        if await cur.fetchone() is None:
            return False
        await conn.execute(
            "INSERT INTO ledger(user_id, delta, kind, note, shop_id) VALUES(?,?,?,?,?)",
            (user_id, amount, kind, (once_key or note) or "бонус", sid),
        )
    return True
