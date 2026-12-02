from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    BOT_TOKEN: str = ""
    OWNER_ID: int = 0
    BOT_USERNAME: str = ""

    DB_PATH: str = "data/app.db"
    BACKUP_DIR: str = "data/backups"

    RATE_LIMIT_PER_MIN: int = 20

    # FSM storage. Пусто -> MemoryStorage (состояния теряются при рестарте).
    FSM_REDIS_URL: str = ""

    # Доступ
    DEMO_PASSWORD: str = ""          # /demo <пароль> -> общая песочница на копии БД
    OPEN_DEMO: bool = False          # /demo без пароля -> личная база с демо-данными
    DEMO_GUEST_DIR: str = "data/demos"
    DEMO_DB_PATH: str = "data/demo.db"
    OPEN_SIGNUP: bool = True         # партнёры могут регистрироваться сами

    # Оплата (Telegram Payments). Пусто = приём выключен, только отметка вручную.
    PAYMENT_PROVIDER_TOKEN: str = ""
    PAYMENT_CURRENCY: str = "RUB"
    PAYMENT_TEST_MODE: bool = True

    # Лицензия: секрет продавца и ключ покупателя
    LICENSE_SECRET: str = ""
    LICENSE_KEY: str = ""

    # Ассистент
    SUPPORT_CHAT_ID: str = ""        # чат/группа поддержки; пусто -> вопросы владельцу
    CHANNEL_ID: str = ""             # канал для постинга товаров; пусто -> /post_* выключено
    WEBAPP_URL: str = ""             # HTTPS-адрес Mini App; пусто -> кнопка-витрина не ставится
    WEBAPP_PORT: int = 8080          # порт HTTP-сервера витрины

    # Бизнес-правила
    DEFAULT_RATE: float = 0.15       # доля партнёра
    MIN_WITHDRAW: float = 100.0
    LOW_STOCK_THRESHOLD: int = 1
    SINGLE_ITEM_MODE: bool = False   # строго одна позиция в заказе

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("OWNER_ID", mode="before")
    @classmethod
    def _blank_owner(cls, v: object) -> object:
        # пустая строка в .env — это «не задано», а не ошибка разбора
        if isinstance(v, str) and not v.strip():
            return 0
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()


def _sync_env_from_txt() -> None:
    """Если правили TOKEN_ВПИСАТЬ_СЮДА.txt или .env.txt — переносим в .env."""
    from pathlib import Path

    root = Path(__file__).resolve().parent
    target = root / ".env"
    for name in (".env.txt", "TOKEN_ВПИСАТЬ_СЮДА.txt"):
        src = root / name
        if not src.exists():
            continue
        try:
            content = src.read_text(encoding="utf-8")
        except OSError:
            continue
        if "BOT_TOKEN=" not in content:
            continue
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if content.strip() != current.strip():
            target.write_text(content, encoding="utf-8")


def _harden_env() -> None:
    """.env с токеном не должен быть читаем другими пользователями."""
    from pathlib import Path

    env = Path(__file__).resolve().parent / ".env"
    try:
        if env.exists() and (env.stat().st_mode & 0o077):
            env.chmod(0o600)
    except OSError:
        pass


_sync_env_from_txt()
_harden_env()
