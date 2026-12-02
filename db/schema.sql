-- Партнёрский CRM-бот. Схема v1.
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------- люди ----------
CREATE TABLE IF NOT EXISTS users (
    id           INTEGER PRIMARY KEY,
    tg_id        INTEGER NOT NULL UNIQUE,
    username     TEXT    NOT NULL DEFAULT '',
    full_name    TEXT    NOT NULL DEFAULT '',
    phone        TEXT    NOT NULL DEFAULT '',
    city         TEXT    NOT NULL DEFAULT '',
    role         TEXT    NOT NULL DEFAULT 'partner',  -- partner|manager|admin|owner
    status       TEXT    NOT NULL DEFAULT 'pending',  -- pending|active|blocked
    partner_code TEXT    NULL UNIQUE,
    rate         REAL    NOT NULL DEFAULT 0.15,       -- доля партнёра
    verified       INTEGER NOT NULL DEFAULT 0,        -- 1 = паспорт подтверждён
    passport_file_id   TEXT NOT NULL DEFAULT '',      -- file_id фото паспорта
    passport_photo_id  TEXT NOT NULL DEFAULT '',      -- v7: фото документа
    passport_video_id  TEXT NOT NULL DEFAULT '',      -- v7: видеокружок с документом
    passport_selfie_id TEXT NOT NULL DEFAULT '',      -- v7: селфи с паспортом
    verification_note  TEXT NOT NULL DEFAULT '',      -- v7: комментарий админа
    verification_status TEXT NOT NULL DEFAULT 'none', -- none|pending|approved|rejected
    verified_at    TEXT    NULL,
    no_buyout      INTEGER NOT NULL DEFAULT 0,        -- 1 = работа без выкупа
    created_at   TEXT    NOT NULL DEFAULT (datetime('now')),
    approved_at  TEXT    NULL
);
CREATE INDEX IF NOT EXISTS ix_users_role ON users(role, status);

-- реквизиты отдельно от users: их маскируем и не отдаём в общие выборки
CREATE TABLE IF NOT EXISTS requisites (
    user_id   INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    bank      TEXT NOT NULL DEFAULT '',
    card_mask TEXT NOT NULL DEFAULT '',
    holder    TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------- каталог и склад ----------
CREATE TABLE IF NOT EXISTS products (
    id         INTEGER PRIMARY KEY,
    sku        TEXT    NOT NULL,
    name       TEXT    NOT NULL,
    brand      TEXT    NOT NULL DEFAULT '',
    price      REAL    NOT NULL DEFAULT 0,   -- цена для покупателя
    cost       REAL    NOT NULL DEFAULT 0,   -- закупка (для маржи)
    category   TEXT    NOT NULL DEFAULT '',  -- Обувь/Одежда/...
    photo_sha  TEXT    NOT NULL DEFAULT '',  -- sha256 файла для /demo_photos
    deleted_at TEXT    NULL,
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_products_sku ON products(sku) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS product_sizes (
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    size       TEXT    NOT NULL,
    qty        INTEGER NOT NULL DEFAULT 0 CHECK (qty >= 0),
    reserved   INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
    PRIMARY KEY (product_id, size)
);

-- журнал движений: reserve|ship|release|return|manual
CREATE TABLE IF NOT EXISTS stock_moves (
    id         INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    size       TEXT    NOT NULL,
    delta      INTEGER NOT NULL,
    reserved   INTEGER NOT NULL DEFAULT 0,  -- изменение резерва
    kind       TEXT    NOT NULL,
    order_id   INTEGER NULL,
    actor_id   INTEGER NULL,
    note       TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_moves_product ON stock_moves(product_id, created_at);

-- таблица размеров бренда: рост/вес -> размер
CREATE TABLE IF NOT EXISTS size_chart (
    id          INTEGER PRIMARY KEY,
    brand       TEXT    NOT NULL DEFAULT '',
    size        TEXT    NOT NULL,
    height_min  INTEGER NOT NULL,
    height_max  INTEGER NOT NULL,
    weight_min  INTEGER NOT NULL,
    weight_max  INTEGER NOT NULL
);

-- ---------- заказы ----------
CREATE TABLE IF NOT EXISTS orders (
    id             INTEGER PRIMARY KEY,
    number         TEXT    NOT NULL UNIQUE,
    partner_id     INTEGER NOT NULL REFERENCES users(id),
    status         TEXT    NOT NULL DEFAULT 'created',
    -- created|confirmed|packed|shipped|delivered|cancelled|returned|closed
    payment_status TEXT    NOT NULL DEFAULT 'unpaid',  -- unpaid|paid|refunded
    pay_method     TEXT    NOT NULL DEFAULT '',
    pay_amount     REAL    NOT NULL DEFAULT 0,
    total          REAL    NOT NULL DEFAULT 0,
    customer_name  TEXT    NOT NULL DEFAULT '',
    customer_phone TEXT    NOT NULL DEFAULT '',
    address        TEXT    NOT NULL DEFAULT '',
    note           TEXT    NOT NULL DEFAULT '',
    track_no       TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL DEFAULT (datetime('now')),
    closed_at      TEXT    NULL
);
CREATE INDEX IF NOT EXISTS ix_orders_partner ON orders(partner_id, created_at);
CREATE INDEX IF NOT EXISTS ix_orders_status ON orders(status, created_at);

CREATE TABLE IF NOT EXISTS order_items (
    id         INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    size       TEXT    NOT NULL,
    qty        INTEGER NOT NULL DEFAULT 1 CHECK (qty > 0),
    price      REAL    NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_items_order ON order_items(order_id);

-- вложения: фото товара и штрихкод; для штрихкода уникальность = антидубль
CREATE TABLE IF NOT EXISTS attachments (
    id          INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    kind        TEXT    NOT NULL,   -- photo|barcode|payproof
    file_id     TEXT    NOT NULL DEFAULT '',
    file_sha    TEXT    NOT NULL DEFAULT '',
    ocr_text    TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_barcode_text
    ON attachments(ocr_text) WHERE kind = 'barcode' AND ocr_text <> '';

CREATE TABLE IF NOT EXISTS order_events (
    id        INTEGER PRIMARY KEY,
    order_id  INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    actor_id  INTEGER NULL,
    from_status TEXT  NOT NULL DEFAULT '',
    to_status   TEXT  NOT NULL DEFAULT '',
    note        TEXT  NOT NULL DEFAULT '',
    at          TEXT  NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_events_order ON order_events(order_id, at);

-- ---------- деньги ----------
CREATE TABLE IF NOT EXISTS ledger (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    order_id   INTEGER NULL REFERENCES orders(id),
    delta      REAL    NOT NULL,               -- + начисление, - выплата/реверс
    kind       TEXT    NOT NULL,               -- accrue|reverse|withdraw|adjust
    note       TEXT    NOT NULL DEFAULT '',
    at         TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_ledger_user ON ledger(user_id, at);

CREATE TABLE IF NOT EXISTS withdrawals (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    amount     REAL    NOT NULL CHECK (amount > 0),
    status     TEXT    NOT NULL DEFAULT 'requested',  -- requested|approved|paid|rejected
    proof_file_id TEXT NOT NULL DEFAULT '',
    note       TEXT    NOT NULL DEFAULT '',
    at         TEXT    NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_withdrawals_status ON withdrawals(status, at);

-- ---------- ассистент ----------
CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY,
    number     INTEGER NOT NULL UNIQUE,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    status     TEXT    NOT NULL DEFAULT 'open',   -- open|answered|closed
    body       TEXT    NOT NULL DEFAULT '',
    answer     TEXT    NOT NULL DEFAULT '',
    answered_by INTEGER NULL,
    created_at TEXT    NOT NULL DEFAULT (datetime('now')),
    answered_at TEXT   NULL
);
CREATE INDEX IF NOT EXISTS ix_tickets_status ON tickets(status, created_at);

-- ---------- индекс поставщиков (общий поиск по артикулам) ----------
CREATE TABLE IF NOT EXISTS supplier_index (
    id           INTEGER PRIMARY KEY,
    supplier_id  TEXT    NOT NULL,
    supplier_name TEXT   NOT NULL DEFAULT '',
    city         TEXT    NOT NULL DEFAULT '',
    sku          TEXT    NOT NULL,
    sizes        TEXT    NOT NULL DEFAULT '',
    total        INTEGER NOT NULL DEFAULT 0,
    price        REAL    NOT NULL DEFAULT 0,
    updated_at   TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE(supplier_id, sku)
);
CREATE INDEX IF NOT EXISTS ix_index_sku ON supplier_index(sku);

CREATE TABLE IF NOT EXISTS index_sync (
    id          INTEGER PRIMARY KEY,
    supplier_id TEXT    NOT NULL,
    supplier_name TEXT  NOT NULL DEFAULT '',
    sku_count   INTEGER NOT NULL DEFAULT 0,
    kind        TEXT    NOT NULL DEFAULT 'import',
    at          TEXT    NOT NULL DEFAULT (datetime('now'))
);
