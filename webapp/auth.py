"""Проверка Telegram WebApp initData (официальная схема, docs: Mini Apps/Validating data).

1. Разобрать query-string initData приложение-небезопасным разбором.
2. hash = HMAC_SHA256(bot_token, "WebAppData") -> ключ.
3. Подписать оставшиеся key=value (отсортированные, разделённые "\\n") и сравнить
   с пришедшим hash через hmac.compare_digest.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from urllib.parse import parse_qsl

_WEBAPP_KEY = b"WebAppData"


def _secret(bot_token: str) -> bytes:
    return hmac.new(_WEBAPP_KEY, bot_token.encode(), hashlib.sha256).digest()


def check_hash(init_data: str, bot_token: str) -> bool:
    """True, если hash в initData корректен для этого токена."""
    if not init_data or not bot_token:
        return False
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        return False
    data = dict(pairs)
    got = data.get("hash", "")
    if not got:
        return False
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs) if k != "hash")
    expected = hmac.new(_secret(bot_token), check_string.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, got)


def verify_init_data(init_data: str, bot_token: str) -> dict | None:
    """Вернуть dict пользователя из initData, если подпись верна и user есть."""
    if not check_hash(init_data, bot_token):
        return None
    raw_user = dict(parse_qsl(init_data)).get("user", "")
    try:
        user = json.loads(raw_user)
    except (TypeError, ValueError):
        return None
    return user if isinstance(user, dict) else None


__all__ = ["check_hash", "verify_init_data"]
