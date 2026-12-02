# Mini App «Витрина каталога»

Небольшое web-приложение внутри бота: сетка товаров, поиск, карточка с выбором размера
и создание заказа активным партнёром. Статика без фреймворков/CDN (кроме
`telegram-web-app.js`), API — `aiohttp` поверх существующего `db/repo.py`.

## Файлы

| Файл | Назначение |
| --- | --- |
| `webapp/server.py` | `create_app(db_path, bot_token)`, все маршруты, запуск |
| `webapp/auth.py` | `verify_init_data(init_data, bot_token)` — проверка подписи Telegram |
| `webapp/photos/` | кэш фото из Bot API (`<file_id>.<ext>`), создаётся при старте |
| `webapp/static/index.html` | разметка: шапка, поиск, чипы, сетка, bottom sheet |
| `webapp/static/app.css` | стили на CSS-переменных `--tg-theme-*` с фолбэком |
| `webapp/static/app.js` | рендер, debounce поиска, заказ, MainButton/BackButton/haptics |
| `tests/test_webapp.py` | тесты подписи и API на временной БД |

## Запуск

```bash
# из корня проекта, с .venv; BOT_TOKEN и DB_PATH берутся из .env
.venv/bin/python -m webapp.server            # http://0.0.0.0:8080
WEBAPP_PORT=9000 .venv/bin/python -m webapp.server   # другой порт
```

Проверка: `curl -s localhost:8080/healthz` → `{"ok": true}`.
Без `BOT_TOKEN` сервер не стартует: без токена initData не проверить.

Сервер ходит в ту же SQLite-базу, что и бот (`DB_PATH`). `db.engine.connect`
включает WAL и `busy_timeout`, так что бот и API работают параллельно.

## HTTPS для Telegram

Telegram Mini App открывает только HTTPS-URL. Локально — туннель:

```bash
# вариант 1: ngrok
ngrok http 8080
# → https://xxxx.ngrok-free.app

# вариант 2: cloudflared
cloudflared tunnel --url http://localhost:8080
# → https://xxxx.trycloudflare.com
```

В BotFather: `/setdomain` → выбрать бота → ввести домен туннеля.
В проде — любой reverse-proxy (Caddy/nginx) с сертификатом.

## Кнопка меню в боте

`bot.py` **не правим** — строки ниже вставить вручную, например в `main()` после
`bot = Bot(...)`, перед `dp.start_polling(...)`:

```python
from aiogram.types import MenuButtonWebApp, WebAppInfo

WEBAPP_URL = "https://xxxx.ngrok-free.app"  # тот же домен, что в /setdomain
await bot.set_chat_menu_button(
    menu_button=MenuButtonWebApp(text="Каталог", web_app=WebAppInfo(url=WEBAPP_URL)),
)
```

Одноразово — inline-кнопка в сообщении:

```python
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

kb = InlineKeyboardMarkup(inline_keyboard=[[
    InlineKeyboardButton(text="Открыть каталог", web_app=WebAppInfo(url=WEBAPP_URL)),
]])
```

## API

Авторизация: заголовок `X-Init-Data: <Telegram.WebApp.initData>`.

| Метод | Путь | Ответ |
| --- | --- | --- |
| GET | `/` | `index.html` |
| GET | `/api/brand` | `{shop_name, tagline}` (без авторизации) |
| GET | `/api/me` | пользователь из БД по `tg_id`; 401 без/с битой подписью, 403 если нет в БД |
| GET | `/api/catalog?category=&q=` | `{categories:[{name,count}], products:[…]}` |
| GET | `/api/product/{id}` | карточка + `available_total`; 404 если нет |
| POST | `/api/order` | `{items:[{id,size,qty}]}` → 201 `{id,number,total}`; 403 неактивный; 409 нет остатка |

Ошибки — `{"error": "...", "code": "..."}`, всегда JSON в UTF-8.

## Фото

Telegram `file_id` браузеру недоступен. Витрина отдаёт картинку, только если файл
есть на диске:

* `webapp/photos/<file_id>.jpg|png|webp` → `/photos/<file>`;
* демо-обложки `demo_photos/<sku>.svg` при совпадении `photo_sha` → `/demo/<file>`.

Если файла нет — фронт рисует монограмму бренда. Можно заранее скачать фото из
Bot API (`getFile` + `https://api.telegram.org/file/bot<token>/<file_path>`) в `webapp/photos/`.

## Тесты и линтер

```bash
.venv/bin/python -m pytest tests/test_webapp.py -q -p no:warnings
.venv/bin/ruff check .
```
