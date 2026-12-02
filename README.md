# MIB — витрина (демо)

Публичная демонстрация витрины Telegram Mini App от **MIB**.

Это **только витрина** — каталог, корзина, отзывы, оформление заказа.
Полный продукт (бот-админка, склад, деньги, выплаты, аналитика, подписки)
в этот репозиторий не входит.

## Что внутри
- `webapp/` — Mini App: HTML/CSS/JS + HTTP API (aiohttp)
- `db/` — доступ к данным (SQLite)
- `services/` — только то, что нужно витрине
- `seed/app.db` — демо-каталог

## Запуск
```bash
pip install -r requirements-render.txt
python -m webapp.server
```

Нужны переменные окружения: `BOT_TOKEN` (для проверки Telegram initData),
`WEBAPP_PORT`, `DB_PATH`.

## Связаться и получить полную версию
Связаться с нами:

- Telegram: **@luciferofficial1337**
- Почта: —
- Сайт: —

Лицензия: см. `LICENSE.txt` (если приложена) — иначе все права у владельца MIB.
