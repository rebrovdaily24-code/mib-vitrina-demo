"""Трек-номера: определение службы, публичные ссылки, опциональный опрос API.

Работает офлайн по умолчанию: определение перевозчика — эвристика по маске,
ссылка строится без сети, `fetch_status` без `TRACK_API_KEY` возвращает None
и в сеть не ходит. aiohttp подключается лениво и только при наличии ключа.
"""
from __future__ import annotations

import os
import re

CDEK = "cdek"
RUSSIAN_POST = "russian_post"
BOXBERRY = "boxberry"
UNKNOWN = "unknown"

CARRIER_NAMES = {
    CDEK: "СДЭК",
    RUSSIAN_POST: "Почта России",
    BOXBERRY: "Boxberry",
    UNKNOWN: "Неизвестная служба",
}

# СДЭК: 10-11 цифр (10 — обычный, 11 — устаревший/внутренний формат)
_RE_CDEK = re.compile(r"^\d{10,11}$")
# Почта России: 14 символов, 2 буквы + 9 цифр + 2 буквы (RU), напр. RR123456789RU
_RE_POST_RU = re.compile(r"^[A-Z]{2}\d{9}[A-Z]{2}$")
# Boxberry: 14 цифр подряд (также встречается буквенный префикс перед ними)
_RE_BOXBERRY = re.compile(r"^[A-Z]{0,3}\d{14}$")
# Яндекс: как правило от 10 до 16 цифр, иногда с префиксом «YA» / дефисами
_RE_YANDEX = re.compile(r"^(?:YA[- ]?)?\d{10,16}$")

# безопасный максимум для пользовательского ввода
MAX_TRACK_LEN = 40


def clean_track(raw: str | None) -> str:
    """Нормализует ввод: обрезка, верхний регистр, без пробелов.

    Возвращает пустую строку для пустого/слишком длинного ввода.
    """
    value = (raw or "").strip().upper()
    value = re.sub(r"\s+", "", value)
    if not value or len(value) > MAX_TRACK_LEN:
        return ""
    return value


def detect_carrier(track_no: str) -> str:
    """Определяет российскую службу доставки по маске трек-номера.

    Возвращает 'cdek' | 'russian_post' | 'boxberry' | 'unknown'.
    Эвристика: Яндекс отдаёт преимущественно 10 цифр (как и СДЭК),
    поэтому 10 цифр трактуются как СДЭК — самый частый случай. Префикс
    «YA» явно указывает на Яндекс, но отдельного кода нет — вернём 'unknown',
    чтобы не путать со СДЭК.
    """
    value = clean_track(track_no)
    if not value:
        return UNKNOWN
    if _RE_POST_RU.match(value):
        return RUSSIAN_POST
    if value.isdigit() and len(value) == 14:
        return BOXBERRY
    if _RE_CDEK.match(value):
        return CDEK
    return UNKNOWN


def describe(carrier: str) -> str:
    """Человекочитаемое имя службы."""
    return CARRIER_NAMES.get(carrier, CARRIER_NAMES[UNKNOWN])


def tracking_url(carrier: str, track_no: str) -> str:
    """Публичная ссылка на трекинг. Для неизвестной службы — пустая строка."""
    value = clean_track(track_no)
    if not value:
        return ""
    if carrier == CDEK:
        return f"https://www.cdek.ru/ru/tracking?order_id={value}"
    if carrier == RUSSIAN_POST:
        return f"https://www.pochta.ru/tracking#{value}"
    if carrier == BOXBERRY:
        return f"https://boxberry.ru/tracking-page?id={value}"
    return ""


def _api_key() -> str:
    return (os.environ.get("TRACK_API_KEY") or "").strip()


async def fetch_status(carrier: str, track_no: str) -> dict | None:
    """Опциональный опрос внешнего API по треку.

    Без `TRACK_API_KEY` (или без aiohttp) — None, сеть не трогаем.
    С ключом — GET на `TRACK_API_URL` (по умолчанию универсальный заглушечный
    эндпоинт), возвращает JSON-словарь или None при любой ошибке.
    Никаких жёстких зависимостей: aiohttp импортируется локально.
    """
    key = _api_key()
    value = clean_track(track_no)
    if not key or not value or carrier == UNKNOWN:
        return None
    try:
        import aiohttp
    except ImportError:
        return None
    url = (os.environ.get("TRACK_API_URL") or "https://api.tracking.example/v1/status").strip()
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session, session.get(
            url,
            params={"track": value, "carrier": carrier},
            headers={"Authorization": f"Bearer {key}"},
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
    except Exception:  # noqa: BLE001 — сеть/JSON: любой сбой = «нет данных»
        return None
    return data if isinstance(data, dict) else None


def status_text(status: dict | None) -> str:
    """Короткая строка статуса из ответа API (для отображения)."""
    if not status:
        return "Статус недоступен (нет ключа API или сети)."
    raw = status.get("status") or status.get("state") or status.get("title") or ""
    text = str(raw).strip()
    return text or "Статус получен, но без описания."
