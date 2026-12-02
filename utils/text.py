"""Экранирование для HTML-разметки Telegram."""
from __future__ import annotations

from html import escape


def safe_html(value: str | None) -> str:
    return escape(value or "", quote=False)
