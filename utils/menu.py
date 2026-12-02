"""Единая сборка главного меню по пользователю.

Одно место, где решается «кому какие кнопки»: персонал видит админку,
активный партнёр без режима «без выкупа» — кнопку верификации.
"""
from __future__ import annotations

from aiogram.types import ReplyKeyboardMarkup

from db.repo import User
from keyboards import kb


def is_staff(user: User | None) -> bool:
    return user is not None and user.role in ("manager", "admin", "owner")


def can_verify(user: User | None) -> bool:
    return user is not None and user.status == "active" and not user.no_buyout


def menu_markup(user: User | None) -> ReplyKeyboardMarkup:
    return kb.main_menu(is_staff(user), can_verify=can_verify(user))
