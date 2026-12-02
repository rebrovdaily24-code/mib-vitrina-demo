"""Лицензионный ключ: бот работает только с валидным ключом.

Ключ — подписанная строка вида:

    PB1-<base64(payload)>-<подпись>

`payload` = JSON {"owner": <tg_id>, "until": "YYYY-MM-DD" | "never",
"plan": "basic|pro|agency"}, подпись — HMAC-SHA256 на секрете продавца.

Зачем так: ключ проверяется **офлайн**, без вашего сервера. Покупатель не
зависит от вашего аптайма, вы не платите за инфраструктуру. Ключ привязан
к Telegram ID владельца — передать другому не выйдет.

Требования:
  PB1-…  — версия формата
  until  — срок действия; "never" для бессрочных
  owner  — если задан, ключ работает только у этого tg_id (0 = любой)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from datetime import date, timedelta

log = logging.getLogger("partnerbot.license")

def _today():
    """Локальная дата: срок ключа привязан к календарю владельца, не к UTC."""
    from datetime import date as _date

    return _date.today()


PREFIX = "PB1"
PLANS = ("basic", "pro", "agency")

# Пожизненные офлайн-ключи: работают БЕЗ LICENSE_SECRET и без ограничения по дате.
# Формат: PBX-<код>. Проверяются локально по чёрному списку отозванных.
OFFLINE_PREFIX = "PBX"
OFFLINE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # без 0/O/1/I/L

# Отозванные коды (заполняется при необходимости)
REVOKED: set[str] = set()


class LicenseError(Exception):
    """Ключ отсутствует, повреждён, просрочен или чужой."""


@dataclass
class License:
    owner: int
    until: date | None
    plan: str

    @property
    def perpetual(self) -> bool:
        return self.until is None

    @property
    def days_left(self) -> int | None:
        if self.until is None:
            return None
        return (self.until - _today()).days

    def describe(self) -> str:
        if self.perpetual:
            return f"{self.plan} · бессрочная"
        left = self.days_left or 0
        warn = f" · осталось {left} дн." if left <= 30 else ""
        return f"{self.plan} · до {self.until}{warn}"


def encode_b64(data: bytes) -> str:
    # '+' '/' встречаются в base64 — заменяем на '-' '_' уже есть,
    # а '=' убираем, чтобы ключ не резался по дефису
    return base64.b64encode(data).decode().rstrip("=")


def decode_b64(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.b64decode(text + pad)


def build_key(payload: dict, secret: str) -> str:
    """Собирает ключ. Используется продавцом при выдаче (scripts/issue_key.py)."""
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    body = encode_b64(raw)
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{PREFIX}-{body}-{encode_b64(sig)}"


def parse_key(key: str, secret: str, *, allow_expired: bool = False) -> License:
    """Проверяет подпись, срок и владельца. Бросает LicenseError.

    ``allow_expired=True`` — проверяет только подпись/формат, не сверяет дату:
    нужно, чтобы продление могло «принять» ключ с прошедшей датой и
    отсчитать срок заново от сегодня.
    """
    if not secret:
        raise LicenseError(
            "Не задан LICENSE_SECRET — проверка подписанного ключа невозможна. "
            "Для пожизненного доступа используйте офлайн-ключ PBX-…"
        )
    parts = (key or "").strip().split("-")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("Ключ имеет неверный формат. Ожидается PB1-…")
    _, body, sig = parts
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    try:
        given = decode_b64(sig)
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("Подпись ключа повреждена.") from exc
    if not hmac.compare_digest(expected, given):
        raise LicenseError("Ключ недействителен (подпись не совпала).")
    try:
        payload = json.loads(decode_b64(body))
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("Содержимое ключа повреждено.") from exc

    plan = str(payload.get("plan", "basic"))
    if plan not in PLANS:
        raise LicenseError(f"Неизвестный тариф в ключе: {plan}")

    until_raw = payload.get("until") or "never"
    until: date | None = None
    if until_raw != "never":
        try:
            until = date.fromisoformat(str(until_raw))
        except ValueError as exc:
            raise LicenseError("Некорректная дата в ключе.") from exc
        # Ключ действует ПО дату включительно: 30 ноября работает 30-го,
        # а 1 декабря уже отклоняется.
        today = _today()
        if until < today and not allow_expired:
            raise LicenseError(f"Срок действия ключа истёк {until} (сегодня {today}).")
    return License(owner=int(payload.get("owner", 0)), until=until, plan=plan)


def is_offline_key(key: str) -> bool:
    return (key or "").strip().upper().startswith(OFFLINE_PREFIX + "-")


def offline_code(key: str) -> str:
    return (key or "").strip().upper().split("-", 1)[1] if "-" in (key or "") else ""


def looks_like_offline_code(code: str) -> bool:
    """Код: 4 группы по 4 символа из разрешённого алфавита."""
    parts = code.split("-")
    if len(parts) != 4 or any(len(p) != 4 for p in parts):
        return False
    return all(ch in OFFLINE_ALPHABET for p in parts for ch in p)


def check_offline(key: str, owner_id: int) -> License:
    """Проверка пожизненного ключа: только локально, сеть не нужна."""
    code = offline_code(key)
    if not looks_like_offline_code(code):
        raise LicenseError("Офлайн-ключ повреждён: проверьте формат PBX-XXXX-XXXX-XXXX-XXXX.")
    if code in REVOKED:
        raise LicenseError("Этот ключ отозван продавцом.")
    return License(owner=0, until=None, plan="lifetime")


def extend_until(current: date | None, add_days: int, *, today: date) -> date:
    """Накопление срока: активная подписка продлевается, истёкшая стартует от сегодня.

    * ``current is None`` — бессрочная: продлевать нечего, остаётся сегодня
      (вызывающий должен проверить perpetual ДО вызова);
    * ``current >= today`` — возврат в срок: current + add_days;
    * ``current < today`` — высыхал: today + add_days.
    """
    if current is not None and current >= today:
        return current + timedelta(days=add_days)
    return today + timedelta(days=add_days)


def make_subscription_key(
    secret: str, plan: str, days: int, owner_id: int, today: date,
) -> tuple[str, date]:
    """Ключ для продавца: срок ``days`` дней от сегодня. Возвращает (ключ, until)."""
    if plan not in PLANS:
        raise LicenseError(f"Неизвестный тариф: {plan}")
    if days <= 0:
        raise LicenseError("Срок должен быть положительным")
    until = today + timedelta(days=days)
    key = build_key({"owner": owner_id, "until": until.isoformat(), "plan": plan}, secret)
    return key, until


def check(key: str, secret: str, owner_id: int) -> License:
    """Сначала офлайн-ключ (не требует секрета), затем обычный подписанный."""
    if is_offline_key(key):
        return check_offline(key, owner_id)
    """Полная проверка: подпись + срок + привязка к владельцу."""
    lic = parse_key(key, secret)
    if lic.owner and owner_id and lic.owner != owner_id:
        raise LicenseError(
            "Ключ выдан для другого Telegram ID. Обратитесь к продавцу."
        )
    if lic.owner and not owner_id:
        raise LicenseError("Укажите OWNER_ID — ключ привязан к аккаунту.")
    return lic
