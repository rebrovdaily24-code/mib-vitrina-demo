"""HTTP-сервер Mini App: статика витрины + JSON API поверх db.repo.

Запуск: ``python -m webapp.server`` (порт 8080, DB_PATH и BOT_TOKEN из .env).

Соединение с SQLite своё (не bot.py): WAL + busy_timeout из db.engine.connect
позволяют читать и писать параллельно с ботом. Все ответы — JSON в UTF-8.
"""
from __future__ import annotations

import asyncio
import gzip
import json as _stdlib_json
import logging
import os
import time
from functools import lru_cache
from pathlib import Path

import aiosqlite
from aiohttp import web
from aiohttp.web_response import ContentCoding

from db import repo
from db.engine import connect, get_setting
from services import activity
from services import promo as promo_service
from services import reviews as reviews_service
from services.branding import DEFAULTS as BRAND_DEFAULTS
from services.demo_photos import digest as demo_digest
from webapp.auth import verify_init_data

log = logging.getLogger("webapp")

STATIC_DIR = Path(__file__).resolve().with_name("static")
INIT_HEADER = "X-Init-Data"
DEMO_DIR = Path("demo_photos")
DEFAULT_PHOTO_DIR = "webapp/photos"   # скачанные из Telegram файлы: <file_id>.<ext>
MAX_QTY_PER_ITEM = 99

# Витрина ездит через медленный туннель (~9 с на запрос): кэшируем то, что
# меняется редко, и отдаём статику с долгим max-age.
CACHE_TTL = 60                          # сек: бренд и категории
STATIC_CACHE_CONTROL = "public, max-age=86400"
COMPRESSIBLE = ("application/json", "text/", "image/svg", "application/javascript",
                "application/xml", "application/manifest")
COMPRESSIBLE_EXTS = (".js", ".mjs", ".css", ".html", ".json", ".svg", ".txt", ".webmanifest")
STATIC_FILES = ("/static/", "/demo/")   # с кучей картинок в demo пережимать нечего
_CACHE: dict[str, tuple[float, object]] = {}


# ---------- помощники ----------


def _json(data: object, status: int = 200, headers: dict[str, str] | None = None) -> web.Response:
    # JSON в UTF-8 без экранирования кириллицы
    return web.json_response(
        data, status=status, headers=headers, dumps=lambda v: _stdlib_json.dumps(v, ensure_ascii=False),
    )


def _err(message: str, status: int, code: str) -> web.Response:
    return _json({"error": message, "code": code}, status)


def _cache_get(key: str) -> object | None:
    hit = _CACHE.get(key)
    if hit is not None and hit[0] > time.monotonic():
        return hit[1]
    _CACHE.pop(key, None)
    return None


def _cache_set(key: str, value: object, ttl: float = CACHE_TTL) -> object:
    _CACHE[key] = (time.monotonic() + ttl, value)
    return value


async def _brand(conn: aiosqlite.Connection) -> dict[str, str]:
    """Бренд из settings с TTL-кэшем (админку сюда не возим каждый запрос)."""
    cached = _cache_get("brand")
    if cached is not None:
        return cached  # type: ignore[return-value]
    name = await get_setting(conn, "shop_name")
    tagline = await get_setting(conn, "shop_tagline")
    return _cache_set("brand", {  # type: ignore[return-value]
        "shop_name": name or BRAND_DEFAULTS["shop_name"],
        "tagline": tagline or BRAND_DEFAULTS["shop_tagline"],
    })


def _photo_ref(photo_dir: Path, file_id: str, sha: str) -> str:
    """URL картинки для <img>.

    file_id Telegram браузеру недоступен: отдаём файл только если он есть на диске.
    Сначала ``<photo_dir>/<file_id>.<ext>`` (кэш скачивания из Bot API, кладёт владелец
    или скрипт), затем демо-обложка ``demo_photos/<sku>.svg`` при совпадении sha
    (см. services/demo_photos.py). Иначе — пустая строка, фронт рисует заглушку.
    """
    if file_id:
        for ext in ("jpg", "jpeg", "png", "webp"):
            if (photo_dir / f"{file_id}.{ext}").is_file():
                return f"/photos/{file_id}.{ext}"
    if sha:
        for svg in _demo_index():
            if svg[0] == sha:
                return f"/demo/{svg[1]}"
    return ""


@lru_cache(maxsize=1)
def _demo_index() -> tuple[tuple[str, str], ...]:
    """Один раз строим [(sha, имя файла)] по demo_photos/*.svg."""
    demo = DEMO_DIR
    if not demo.is_dir():
        return ()
    out: list[tuple[str, str]] = []
    for svg in sorted(demo.glob("*.svg")):
        try:
            out.append((demo_digest(svg), svg.name))
        except OSError:
            continue
    return tuple(out)


async def _product_photo(conn: aiosqlite.Connection, product_id: int) -> tuple[str, str]:
    """(file_id, sha) — как в routers/search.py, но с try на отсутствующие колонки."""
    file_id = ""
    try:
        cur = await conn.execute("SELECT photo_file_id FROM products WHERE id = ?", (product_id,))
        row = await cur.fetchone()
        filed = row["photo_file_id"] if row is not None else ""
        file_id = filed or ""
    except (aiosqlite.Error, KeyError, IndexError):
        file_id = ""
    try:
        sha = await repo.photo_sha(conn, product_id)
    except aiosqlite.Error:
        sha = ""
    return file_id, sha


def _sizes(p: repo.Product) -> list[dict[str, object]]:
    # ВНИМАНИЕ: Product.available — property на dict'ах sizes/reserved. Для товара,
    # загруженного через list_products/by_category, sizes и reserved это ОДИН объект
    # (list_products присваивает p.sizes[s] и p.reserved[s] один и тот же int),
    # поэтому available схлопывается в нули. Считаем вычитание явно.
    return [
        {"size": s, "qty": int(q) - int(p.reserved.get(s, 0))}
        for s, q in p.sizes.items()
        if int(q) - int(p.reserved.get(s, 0)) > 0
    ]


async def _rating(conn: aiosqlite.Connection, product_id: int) -> dict:
    """{avg, count} из reviews; до миграции v13 таблицы нет — нули."""
    try:
        return await reviews_service.rating_summary(conn, product_id)
    except aiosqlite.Error:
        return {"avg": 0.0, "count": 0}


async def _product_dto(conn: aiosqlite.Connection, photo_dir: Path, p: repo.Product) -> dict:
    file_id, sha = await _product_photo(conn, p.id)
    rating = await _rating(conn, p.id)
    return {
        "id": p.id,
        "sku": p.sku,
        "name": p.name,
        "brand": p.brand,
        "price": round(p.price, 2),
        "category": p.category or "Прочее",
        "sizes": _sizes(p),
        "photo": _photo_ref(photo_dir, file_id, sha),
        "rating_avg": rating["avg"],
        "rating_count": rating["count"],
    }


async def _current_user(request: web.Request) -> repo.User:
    """Пользователь по подписанному X-Init-Data.

    401 — заголовка нет/подпись неверна, 403 — подпись верна, но такого tg_id нет в БД.
    """
    init_data = request.headers.get(INIT_HEADER, "")
    tg_user = verify_init_data(init_data, request.app["bot_token"])
    try:
        tg_id = int((tg_user or {}).get("id") or 0)
    except (TypeError, ValueError):
        tg_id = 0
    if tg_user is None or tg_id <= 0:
        raise web.HTTPUnauthorized
    user = await repo.get_user(request.app["conn"], tg_id)
    if user is None:
        raise web.HTTPForbidden
    return user


# ---------- обработчики ----------


async def index_page(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def api_brand(request: web.Request) -> web.Response:
    return _json(await _brand(request.app["conn"]))


STATE_LABELS = {
    "created": "К отправке",
    "confirmed": "Принят",
    "packed": "Упаковано",
    "shipped": "Отправлен",
    "delivered": "Доставлен",
    "closed": "Закрыт",
    "cancelled": "Отменён",
    "returned": "Возврат",
}

ORDER_STATUS_LABELS = {
    "pending": "На проверке",
    "active": "Активен",
    "blocked": "Заблокирован",
    "rejected": "Отклонён",
}


async def _balance(conn: aiosqlite.Connection, user_id: int) -> dict[str, float]:
    try:
        data = await repo.balance(conn, user_id)
        return {k: round(float(v or 0), 2) for k, v in data.items()}
    except aiosqlite.Error:
        return {"available": 0.0, "accrued": 0.0, "paid": 0.0, "pending": 0.0, "total": 0.0}


async def _touch_webapp(conn: aiosqlite.Connection, user: repo.User) -> None:
    """Логирует вход в витрину; никогда не роняет эндпоинт."""
    try:
        await activity.log_action(conn, user.id, user.tg_id, "webapp")
    except Exception:
        log.debug("webapp activity log failed", exc_info=True)


async def api_me(request: web.Request) -> web.Response:
    user = await _current_user(request)
    conn = request.app["conn"]
    await _touch_webapp(conn, user)
    return _json(await _me_dto(conn, user))


async def _me_dto(conn: aiosqlite.Connection, user: repo.User) -> dict:
    return {
        "id": user.id,
        "tg_id": user.tg_id,
        "username": user.username,
        "full_name": user.full_name,
        "status": user.status,
        "status_label": ORDER_STATUS_LABELS.get(user.status, user.status),
        "role": user.role,
        "partner_code": user.partner_code,
        "rate": user.rate,
        "active": user.status == "active",
        "balance": await _balance(conn, user.id),
    }


async def _orders_dto(conn: aiosqlite.Connection, user_id: int, limit: int = 20) -> list[dict]:
    orders = await repo.list_orders(conn, partner_id=user_id, limit=limit)
    out: list[dict] = []
    for o in orders:
        # list_orders не грузит позиции (Order.items == []), а count/sum по
        # пустому списку схлопывается в 0 — читаем строки заказа отдельно.
        order = await repo.get_order(conn, o.id) or o
        items = [
            {"product_id": pid, "size": size, "qty": int(qty), "price": round(price, 2)}
            for pid, size, qty, price in order.items
        ]
        extras = await repo.get_order_extras(conn, order.id)
        out.append({
            "id": order.id,
            "number": order.number,
            "status": order.status,
            "status_label": STATE_LABELS.get(order.status, order.status),
            "payment_status": order.payment_status,
            "total": round(order.total, 2),
            "discount": round(extras.discount, 2) if extras else 0.0,
            "grand_total": round(float(repo.order_grand_total(order, extras)), 2),
            "track_no": order.track_no,
            "created_at": order.created_at,
            "items_count": sum(int(qty) for _, _, qty, _ in order.items),
            "items": items,
        })
    return out


async def api_my_orders(request: web.Request) -> web.Response:
    user = await _current_user(request)
    return _json({
        "orders": await _orders_dto(request.app["conn"], user.id),
        "balance": await _balance(request.app["conn"], user.id),
    })


async def _category_counts(conn: aiosqlite.Connection) -> list[tuple[str, int]]:
    """repo.categories, но число позиций считается через set(id).

    repo.categories берёт COUNT(*) по JOIN products x product_sizes: у товара
    с N размерами в наличии позиция засчитывается N раз («Одежда 2» при одном
    товаре). В SQLite это поведение группировки, исправить не меняя repo.py нельзя,
    поэтому пересчитываем по id. Роняемся на repo.categories только при ошибке.
    """
    try:
        cur = await conn.execute(
            "SELECT COALESCE(NULLIF(p.category, ''), 'Прочее') AS cat, p.id "
            "FROM products p JOIN product_sizes s ON s.product_id = p.id "
            "WHERE p.deleted_at IS NULL AND s.qty - s.reserved > 0 GROUP BY p.id",
        )
        seen: dict[str, set[int]] = {}
        for r in await cur.fetchall():
            seen.setdefault(r["cat"], set()).add(int(r["id"]))
        return sorted(((name, len(ids)) for name, ids in seen.items()), key=lambda x: (-x[1], x[0]))
    except aiosqlite.Error:
        return await repo.categories(conn)


async def _cached_categories(conn: aiosqlite.Connection) -> list[tuple[str, int]]:
    """_category_counts под TTL-кэшем: стартовая страница не бьёт БД повторно."""
    cached = _cache_get("categories")
    if cached is not None:
        return cached  # type: ignore[return-value]
    return _cache_set("categories", await _category_counts(conn))  # type: ignore[return-value]


# ---------- фильтры и сортировка каталога ----------

SORTS = ("price_asc", "price_desc", "new", "popular")


def _opt_float(raw: str | None) -> float | None:
    """Число из query или None (пусто/мусор не ломают выдачу)."""
    if raw is None or not str(raw).strip():
        return None
    try:
        return float(str(raw).replace(",", ".").strip())
    except ValueError:
        return None


def _free_sizes(p: repo.Product) -> set[str]:
    """Набор размеров с положительным остатком (в list_products sizes и reserved — один dict)."""
    return {
        s.strip().casefold()
        for s in p.sizes
        if int(p.sizes.get(s, 0)) - int(p.reserved.get(s, 0)) > 0
    }


def _apply_filters(
    products: list[repo.Product], *,
    min_price: float | None, max_price: float | None, brand: str, size: str,
) -> list[repo.Product]:
    """Фильтр в Python: цена, бренд (без регистра), доступный размер."""
    if min_price is not None:
        products = [p for p in products if p.price >= min_price]
    if max_price is not None:
        products = [p for p in products if p.price <= max_price]
    if brand:
        needle = brand.casefold()
        products = [p for p in products if (p.brand or "").casefold() == needle]
    if size:
        wanted = size.strip().casefold()
        products = [p for p in products if wanted in _free_sizes(p)]
    return products


async def _order_counts(conn: aiosqlite.Connection, pids: list[int]) -> dict[int, int]:
    """Число строк заказов по товару — для sort=popular (repo.py не трогаем)."""
    if not pids:
        return {}
    marks = ",".join("?" for _ in pids)
    try:
        cur = await conn.execute(
            "SELECT product_id, COUNT(*) AS n FROM order_items "
            f"WHERE product_id IN ({marks}) GROUP BY product_id",
            tuple(pids),
        )
        return {int(r["product_id"]): int(r["n"]) for r in await cur.fetchall()}
    except aiosqlite.Error:
        return {}


async def _sort_products(
    conn: aiosqlite.Connection, products: list[repo.Product], sort: str,
) -> list[repo.Product]:
    if sort == "price_asc":
        return sorted(products, key=lambda p: (p.price, p.id))
    if sort == "price_desc":
        return sorted(products, key=lambda p: (-p.price, p.id))
    if sort == "new":
        return sorted(products, key=lambda p: -p.id)   # id растёт вместе с created_at
    if sort == "popular":
        counts = await _order_counts(conn, [p.id for p in products])
        return sorted(products, key=lambda p: (-counts.get(p.id, 0), -p.total_available, p.id))
    return products


async def _select_catalog(
    conn: aiosqlite.Connection, *, category: str, q: str,
    min_price: float | None, max_price: float | None, brand: str, size: str, sort: str,
) -> tuple[list[dict], list[repo.Product]]:
    """(categories [{name,count}], товары) — общее для /api/catalog и /api/bootstrap."""
    cat_rows = await _cached_categories(conn)
    cats = [{"name": name, "count": n} for name, n in cat_rows]

    if q:
        products = await repo.find_products(conn, q, limit=60)
    elif category:
        products = await repo.by_category(conn, category)
    else:
        acc: list[repo.Product] = []
        for name, _ in cat_rows:
            acc.extend(await repo.by_category(conn, name))
        products = acc
    products = [p for p in products if p.total_available > 0]
    products = _apply_filters(
        products, min_price=min_price, max_price=max_price, brand=brand, size=size,
    )
    products = await _sort_products(conn, products, sort)
    return cats, products


async def api_catalog(request: web.Request) -> web.Response:
    conn = request.app["conn"]
    photo_dir = request.app["photo_dir"]
    category = (request.query.get("category") or "").strip()
    q = (request.query.get("q") or "").strip()
    min_price = _opt_float(request.query.get("min_price"))
    max_price = _opt_float(request.query.get("max_price"))
    brand = (request.query.get("brand") or "").strip()
    size = (request.query.get("size") or "").strip()
    sort = (request.query.get("sort") or "").strip()
    if sort not in SORTS:
        sort = ""

    cats, products = await _select_catalog(
        conn, category=category, q=q, min_price=min_price, max_price=max_price,
        brand=brand, size=size, sort=sort,
    )
    items = [await _product_dto(conn, photo_dir, p) for p in products]
    return _json({
        "categories": cats,
        "products": items,
        "query": q,
        "category": category,
        "sort": sort,
    })


async def api_bootstrap(request: web.Request) -> web.Response:
    """GET /api/bootstrap — все стартовые данные одним ответом (туннель медленный).

    {brand, me, categories, products, flags:{pay_enabled}}. initData необязателен:
    без него me=null, и это 200 — витрина сначала рисует каталог, потом логин.
    """
    conn = request.app["conn"]
    photo_dir = request.app["photo_dir"]
    me = None
    try:
        user = await _current_user(request)
    except web.HTTPException as exc:
        if exc.status not in (401, 403):
            raise
    else:
        await _touch_webapp(conn, user)
        me = await _me_dto(conn, user)

    cats, products = await _select_catalog(
        conn, category="", q="", min_price=None, max_price=None, brand="", size="", sort="",
    )
    items = [await _product_dto(conn, photo_dir, p) for p in products]
    body = {
        "brand": await _brand(conn),
        "me": me,
        "categories": cats,
        "products": items,
        "flags": {"pay_enabled": _pay_enabled(request)},
    }
    return _json(body, headers={"Cache-Control": "private, no-cache"})


def _pay_enabled(request: web.Request) -> bool:
    """Оплата включена, если задан PAYMENT_PROVIDER_TOKEN (как в api_pay).

    create_app кладёт токен в app["payment_token"]; без него (тесты, прямой
    create_app) читаем настройки и запоминаем результат в app.
    """
    token = request.app.get("payment_token")
    if token is None:
        from config import get_settings

        token = get_settings().PAYMENT_PROVIDER_TOKEN
        request.app["payment_token"] = token
    return bool(token)


async def api_reviews(request: web.Request) -> web.Response:
    """GET /api/reviews/{pid} → {summary, items, can_review}. can_review — если есть initData."""
    conn = request.app["conn"]
    try:
        pid = int(request.match_info["pid"])
    except (KeyError, ValueError):
        return _err("Некорректный id товара.", 400, "bad_id")
    limit = request.query.get("limit")
    try:
        limit_n = max(1, min(100, int(limit))) if limit else 20
    except ValueError:
        limit_n = 20
    try:
        summary = await reviews_service.rating_summary(conn, pid)
        items = await reviews_service.list_reviews(conn, pid, limit=limit_n)
    except aiosqlite.Error:
        return _err("Отзывы недоступны: выполните db.migrate_v13.", 503, "db_error")
    can = False
    mine_ids: set[int] = set()
    if request.headers.get(INIT_HEADER):
        try:
            user = await _current_user(request)
        except web.HTTPException:
            user = None
        if user is not None:
            can = await reviews_service.can_review(conn, pid, user.id, user.tg_id)
            ids = [int(item["id"]) for item in items]
            if ids:
                marks = ",".join("?" for _ in ids)
                cur = await conn.execute(
                    f"SELECT id FROM reviews WHERE id IN ({marks}) AND user_id = ?",
                    (*ids, user.id),
                )
                mine_ids = {int(r["id"]) for r in await cur.fetchall()}
                for item in items:
                    if item["id"] in mine_ids:
                        item["mine"] = True
    return _json({"summary": summary, "items": items, "can_review": can})


async def api_review_create(request: web.Request) -> web.Response:
    """POST /api/reviews {product_id, rating, text} — только по полученному заказу."""
    user = await _current_user(request)
    try:
        payload = await request.json()
    except ValueError:
        return _err("Ожидается JSON.", 400, "bad_json")
    if not isinstance(payload, dict):
        return _err("Ожидается JSON-объект.", 400, "bad_json")
    try:
        pid = int(payload.get("product_id") or payload.get("id") or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid <= 0:
        return _err("Нужен product_id.", 400, "bad_product")
    try:
        rating = reviews_service.normalize_rating(payload.get("rating"))
    except ValueError as exc:
        return _err(str(exc), 400, "bad_rating")
    text = reviews_service.normalize_text(payload.get("text"))
    conn = request.app["conn"]
    if await repo.get_product(conn, pid) is None:
        return _err("Товар не найден.", 404, "not_found")
    try:
        if not await reviews_service.can_review(conn, pid, user.id, user.tg_id):
            return _err("Отзыв можно оставить после получения заказа.", 403, "cannot_review")
        review_id = await reviews_service.add_review(
            conn, pid, user.id, user.tg_id, rating, text,
        )
        summary = await reviews_service.rating_summary(conn, pid)
    except aiosqlite.Error:
        return _err("Отзывы недоступны: выполните db.migrate_v13.", 503, "db_error")
    return _json({"id": review_id, "product_id": pid, "summary": summary}, status=201)


async def api_product(request: web.Request) -> web.Response:
    conn = request.app["conn"]
    try:
        pid = int(request.match_info["pid"])
    except (KeyError, ValueError):
        return _err("Некорректный id товара.", 400, "bad_id")
    p = await repo.get_product(conn, pid)
    if p is None:
        return _err("Товар не найден.", 404, "not_found")
    dto = await _product_dto(conn, request.app["photo_dir"], p)
    dto["available_total"] = p.total_available
    return _json(dto)


def _parse_items(raw: object) -> list[tuple[int, str, int]]:
    """Список позиций [{id|product_id, size, qty}]. Принимаются оба названия ключа."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("Пустой список позиций.")
    items: list[tuple[int, str, int]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("Каждая позиция — объект {id,size,qty}.")
        pid = int(entry.get("product_id") or entry.get("id") or 0)
        size = str(entry.get("size") or "").strip()
        qty = int(entry.get("qty") or 1)
        if pid <= 0 or not size:
            raise ValueError("У позиции нужны id и size.")
        if not 1 <= qty <= MAX_QTY_PER_ITEM:
            raise ValueError(f"Количество от 1 до {MAX_QTY_PER_ITEM}.")
        items.append((pid, size, qty))
    return items


def _order_payload(payload: dict) -> object:
    """items — список; обратная совместимость: oдиночная позиция {id,size,qty}."""
    raw = payload.get("items")
    if raw is None and (payload.get("id") or payload.get("product_id")):
        raw = [payload]
    return raw


async def _cart_total(conn: aiosqlite.Connection, items: list[tuple[int, str, int]]) -> float:
    total = 0.0
    for pid, _size, qty in items:
        p = await repo.get_product(conn, pid)
        if p is None:
            raise ValueError("Товар не найден.")
        total += p.price * qty
    return total


async def api_promo(request: web.Request) -> web.Response:
    """POST {code, items?} → {ok, discount, total, error}. Только проверка, без применения."""
    await _current_user(request)
    try:
        payload = await request.json()
    except ValueError:
        return _err("Ожидается JSON.", 400, "bad_json")
    if not isinstance(payload, dict):
        return _err("Ожидается JSON-объект.", 400, "bad_json")
    code = str(payload.get("code") or "").strip()
    conn = request.app["conn"]
    total = float(payload.get("total") or 0)
    if not total and payload.get("items") is not None:
        try:
            total = await _cart_total(conn, _parse_items(payload.get("items")))
        except (TypeError, ValueError) as exc:
            return _json({"ok": False, "discount": 0.0, "error": str(exc)}, status=200)
    try:
        row = await promo_service.validate(conn, code, total)
    except promo_service.PromoError as exc:
        return _json({"ok": False, "discount": 0.0, "total": round(total, 2), "error": str(exc)})
    discount = promo_service.compute(row["kind"], float(row["value"]), total)
    return _json({
        "ok": True,
        "code": promo_service.normalize(code),
        "kind": row["kind"],
        "value": float(row["value"]),
        "discount": discount,
        "total": round(total, 2),
        "grand_total": round(max(0.0, total - discount), 2),
        "error": None,
    })


async def api_order(request: web.Request) -> web.Response:
    user = await _current_user(request)
    if user.status != "active":
        return _err("Заказы доступны только активным партнёрам.", 403, "inactive")
    try:
        payload = await request.json()
    except ValueError:
        return _err("Ожидается JSON.", 400, "bad_json")
    if not isinstance(payload, dict):
        return _err("Ожидается JSON-объект.", 400, "bad_json")
    try:
        items = _parse_items(_order_payload(payload))
    except (TypeError, ValueError) as exc:
        return _err(str(exc), 400, "bad_items")

    conn = request.app["conn"]
    customer = {
        "name": str(payload.get("name") or user.full_name or "").strip(),
        "phone": str(payload.get("phone") or user.phone or "").strip(),
        "address": str(payload.get("address") or "").strip(),
    }
    try:
        order = await repo.create_order(conn, user.id, items, customer, {"method": "mini_app", "amount": 0.0})
    except repo.RepoError as exc:
        # чаще всего: нет остатка на размер или товар снят с продажи
        return _err(str(exc), 409, "conflict")

    # Промокод применяется после создания (как в routers/orders.py): сбой кода не отменяет заказ.
    promo_code = promo_service.normalize(str(payload.get("promo") or payload.get("promo_code") or ""))
    discount = 0.0
    promo_error = None
    if promo_code:
        try:
            discount = await promo_service.apply(conn, promo_code, order.id, user.id, order.total)
            await repo.set_order_extras(conn, order.id, promo_code=promo_code, discount=discount)
        except promo_service.PromoError as exc:
            discount, promo_error = 0.0, str(exc)
    return _json({
        "id": order.id,
        "number": order.number,
        "status": order.status,
        "total": round(order.total, 2),
        "discount": round(discount, 2),
        "grand_total": round(max(0.0, order.total - discount), 2),
        "promo": promo_code or None,
        "promo_error": promo_error,
        "items": len(order.items) or len(items),
    }, status=201)


async def api_pay(request: web.Request) -> web.Response:
    """Ссылка на оплату картой для заказа (Mini App → openInvoice)."""
    conn = request.app["conn"]
    user = await _current_user(request)
    try:
        body = await request.json()
        order_id = int(body.get("order_id") or 0)
    except (ValueError, AttributeError):
        return _err("Ожидается JSON с order_id.", 400, "bad_json")
    order = await repo.get_order(conn, order_id)
    if order is None or order.partner_id != user.id:
        return _err("Заказ не найден.", 404, "not_found")
    if order.payment_status == "paid":
        return _err("Заказ уже оплачен.", 409, "already_paid")
    from config import get_settings
    from webapp.pay import pay_url_for_order

    settings = get_settings()
    res = await pay_url_for_order(
        conn, settings.PAYMENT_PROVIDER_TOKEN, request.app.get("bot"), order_id,
    )
    return _json(res) if res.get("ok") else _err(res.get("error", ""), 409, res.get("code", "pay"))


async def api_cart_ping(request: web.Request) -> web.Response:
    """Клиент сообщает о непустой корзине — для напоминаний о брошенной корзине."""
    conn = request.app["conn"]
    user = await _current_user(request)
    try:
        items = int((await request.json()).get("items") or 0)
    except (ValueError, AttributeError):
        items = 0
    from services import cart_reminder

    await cart_reminder.handle_cart_ping(conn, request.app.get("bot"), user.tg_id, items)
    return _json({"ok": True})


@web.middleware
async def error_middleware(request: web.Request, handler):
    """Единый JSON для ошибок и понятный текст для несуществующих путей."""
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        if exc.status < 400:
            raise
        msg, code = _HTTP_CODES.get(exc.status, ("Ошибка запроса.", "http_error"))
        return _err(msg, exc.status, code)
    except aiosqlite.Error:
        log.exception("db error on %s", request.path)
        return _err("Временная ошибка каталога, повторите.", 503, "db_error")
    except Exception:
        log.exception("unhandled error on %s", request.path)
        return _err("Внутренняя ошибка сервера.", 500, "internal")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    return response


@web.middleware
async def static_cache_middleware(request: web.Request, handler):
    """Долгий max-age для /static/* и 304 по If-None-Match/If-Modified-Since.

    aiohttp.web.FileResponse сам ставит ETag и Last-Modified и умеет отвечать
    304, но «по тегу» (If-None-Match). Дата-условный If-Modified-Since он
    игнорирует, поэтому проверяем его здесь — это снимает повторную выкачку
    app.css/app.js через туннель.
    """
    is_static = any(request.path.startswith(p) for p in STATIC_FILES)
    ims = request.if_modified_since
    if is_static and ims is not None and request.method in ("GET", "HEAD"):
        # datetime или None (кривая дата) — сравнение только если распарсилось
        rel = request.path.split("/", 2)[-1]
        root = STATIC_DIR if request.path.startswith("/static/") else DEMO_DIR
        try:
            st = (root / rel).stat()
        except OSError:
            st = None
        if st is not None and st.st_mtime <= ims.timestamp():
            etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'   # как у FileResponse
            not_modified = web.Response(status=304)
            not_modified.headers["Cache-Control"] = STATIC_CACHE_CONTROL
            not_modified.headers["ETag"] = etag
            not_modified.last_modified = st.st_mtime
            return not_modified
    # If-None-Match обрабатывает FileResponse сам (304 + ETag).
    response = await handler(request)
    if is_static and response.status == 200:
        response.headers.setdefault("Cache-Control", STATIC_CACHE_CONTROL)
    return response


@web.middleware
async def compress_middleware(request: web.Request, handler):
    """gzip текстовых ответов без Content-Encoding, включая FileResponse.

    Response.enable_compression происходит на старте записи, а у FileResponse
    свой prepare(), который его не запускает. Поэтому для статики оборачиваем
    writer: сжимаем те же типы, что и aiohttp, при Accept-Encoding: gzip/deflate.
    """
    response = await handler(request)

    # Уже сжато (#1), 304/204 (#2, #3), нет Accept-Encoding (#4).
    if response.headers.get("Content-Encoding"):
        return response
    if response.status in (204, 304) or not getattr(response, "body", None):
        return response
    if "gzip" not in request.headers.get("Accept-Encoding", "") and \
            "deflate" not in request.headers.get("Accept-Encoding", ""):
        return response
    ctype = (response.content_type or "").lower()
    # aiohttp отдаёт .js/.css как octet-stream (mimetypes без .js в системе),
    # поэтому смотрим и на расширение пути.
    if not (
        any(ctype.startswith(t) for t in COMPRESSIBLE)
        or request.path.endswith(COMPRESSIBLE_EXTS)
    ):
        return response

    if isinstance(response, web.FileResponse):
        # Файл читаем в память и сжимаем на месте: sendfile() обошёл бы и
        # writer-сжатие, и тогда на сжатый заголовок пришли бы сырые байты.
        # Статика мелкая (десятки КБ), это дешевле повторной выкачки.
        original_prepare = response.prepare

        async def prepare(req: web.Request, _orig=original_prepare):
            writer = await _orig(req)
            if writer is not None and response.status == 200:
                response.headers["Content-Encoding"] = "gzip"
            return writer

        response.prepare = prepare  # type: ignore[method-assign]
        try:
            data = await asyncio.to_thread(response._path.read_bytes)
        except OSError:
            return response
        response.body = await asyncio.to_thread(gzip.compress, data, 6)
        response.headers["Vary"] = "Accept-Encoding"
        return response

    # gzip, а не enable_compression(): тот выбирает первый coding из
    # Accept-Encoding, а TestClient шлёт "deflate, gzip" и получает deflate.
    response.enable_compression(ContentCoding.gzip)
    response.headers["Vary"] = "Accept-Encoding"
    return response


_HTTP_CODES = {
    401: ("Требуется вход через Telegram.", "unauthorized"),
    403: ("Доступ запрещён.", "forbidden"),
    404: ("Не найдено.", "not_found"),
    405: ("Метод не поддерживается.", "method_not_allowed"),
}


# ---------- жизненный цикл ----------


async def _on_startup(app: web.Application) -> None:
    app["conn"] = await connect(app["db_path"])
    _CACHE.clear()   # кэш процесса: новая БД в тестах не должна видеть старые ответы


async def _on_cleanup(app: web.Application) -> None:
    await app["conn"].close()
    _CACHE.clear()


def create_app(
    db_path: str, bot_token: str, *, photo_dir: str | Path | None = None,
) -> web.Application:
    """Приложение Mini App. Общие файлы: тот же db_path, что у бота (WAL)."""
    app = web.Application(middlewares=[compress_middleware, static_cache_middleware, error_middleware])
    app["db_path"] = str(db_path)
    app["bot_token"] = bot_token or ""
    try:
        from config import get_settings

        app["payment_token"] = get_settings().PAYMENT_PROVIDER_TOKEN
    except Exception:  # noqa: BLE001 — конфиг не должен валить старт ради флага
        app["payment_token"] = ""
    app["photo_dir"] = Path(photo_dir or DEFAULT_PHOTO_DIR)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)

    app.router.add_get("/", index_page)
    app.router.add_get("/healthz", lambda _r: _json({"ok": True}))
    app.router.add_get("/api/brand", api_brand)
    app.router.add_get("/api/me", api_me)
    app.router.add_get("/api/my/orders", api_my_orders)
    app.router.add_get("/api/me/orders", api_my_orders)
    app.router.add_post("/api/promo", api_promo)
    app.router.add_get("/api/catalog", api_catalog)
    app.router.add_get("/api/bootstrap", api_bootstrap)
    app.router.add_get("/api/product/{pid}", api_product)
    app.router.add_get("/api/reviews/{pid}", api_reviews)
    app.router.add_post("/api/reviews", api_review_create)
    app.router.add_post("/api/order", api_order)
    app.router.add_post("/api/pay", api_pay)
    app.router.add_post("/api/cart/ping", api_cart_ping)
    app.router.add_static("/static/", STATIC_DIR, show_index=False)

    app["photo_dir"].mkdir(parents=True, exist_ok=True)
    app.router.add_static("/photos/", app["photo_dir"], show_index=False)
    if DEMO_DIR.is_dir():
        app.router.add_static("/demo/", DEMO_DIR, show_index=False)
    return app


def build_app_from_env() -> web.Application:
    from config import get_settings

    settings = get_settings()
    if not settings.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN пуст — заполните .env (без него initData не проверить).")
    # На хостинге (Render) постоянного диска нет: если DB_PATH не существует —
    # берём базу из seed/app.db, лежащую рядом с проектом.
    from pathlib import Path

    db_path = Path(settings.DB_PATH)
    seed = Path(__file__).resolve().parent.parent / "seed" / "app.db"
    if (not db_path.exists() or not _has_products(db_path)) and seed.exists():
        db_path.parent.mkdir(parents=True, exist_ok=True)
        import shutil

        shutil.copyfile(seed, db_path)
    return create_app(str(db_path), settings.BOT_TOKEN)


def _has_products(path: Path) -> bool:
    import sqlite3

    try:
        con = sqlite3.connect(path)
        try:
            return con.execute("SELECT COUNT(*) FROM products").fetchone()[0] > 0
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return False


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("WEBAPP_PORT", "8080"))
    web.run_app(build_app_from_env(), host="0.0.0.0", port=port, print=None)


if __name__ == "__main__":
    main()
