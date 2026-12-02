"""Брендинг и базовые настройки магазина.

Одно место, откуда берутся редактируемые из админки значения: название,
слоган, контакт менеджера, город по умолчанию. Источник — таблица settings
через db.engine. Значения хранятся как есть (объявлены для Telegram HTML
при рендере — через safe_html).
"""
from __future__ import annotations

import aiosqlite

from db.engine import get_setting
from utils.fmt import money
from utils.text import safe_html

# Значения по умолчанию должны совпадать с db/migrate_v8.DEFAULTS.
DEFAULTS: dict[str, str] = {
    "shop_name": "MIB",
    "shop_tagline": "Партнёрская CRM",
    "support_contact": "",
    "default_city": "",
}

# Ключ в settings -> поле бренда.
_FIELDS = {
    "name": "shop_name",
    "tagline": "shop_tagline",
    "support_contact": "support_contact",
    "default_city": "default_city",
}

__all__ = ["DEFAULTS", "fmt_money", "get_brand", "render_start"]


async def get_brand(conn: aiosqlite.Connection) -> dict[str, str]:
    """Вернуть {name, tagline, support_contact, default_city}.

    Отсутствующий в БД ключ подменяется дефолтом (миграция не обязательна).
    """
    brand: dict[str, str] = {}
    for field, key in _FIELDS.items():
        value = await get_setting(conn, key)
        brand[field] = value if value is not None else DEFAULTS[key]
    return brand


def fmt_money(value: float) -> str:
    """Переиспользуем денежный формат проекта (utils.fmt.money)."""
    return money(value)


def render_start(brand: dict[str, str], rate: float, name: str) -> str:
    """Собрать приветственный текст с подстановкой бренда.

    Возвращает HTML-безопасную строку: значения из админки экранируются,
    разметка (b/code) остаётся рабочей.
    """
    shop = safe_html(brand.get("name") or DEFAULTS["shop_name"])
    tagline = safe_html(brand.get("tagline") or DEFAULTS["shop_tagline"])
    who = safe_html(name or "друг")
    contact = brand.get("support_contact") or ""

    lines = [
        f"👋 Привет, <b>{who}</b>!",
        "",
        f"<b>{shop}</b> · {tagline}",
        "",
        f"Ваша ставка: <b>{rate:.0%}</b>. Минимальный вывод — {fmt_money(100)}.",
    ]
    if contact:
        lines += ["", f"Вопрос менеджеру: {safe_html(contact)}"]
    return "\n".join(lines)
