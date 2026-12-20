CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL CHECK (role IN ('customer','staff','owner')),
    display_name TEXT NOT NULL,
    phone TEXT UNIQUE,
    password_hash TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS session_users ON sessions(user_id);
CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS stylists (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL, title TEXT NOT NULL, intro TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL, category TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK(duration_minutes > 0 AND duration_minutes % 30 = 0),
    price_cents INTEGER NOT NULL CHECK(price_cents > 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS vip_tiers (
    id INTEGER PRIMARY KEY,
    tier INTEGER NOT NULL UNIQUE, name TEXT NOT NULL,
    threshold_cents INTEGER NOT NULL UNIQUE CHECK(threshold_cents >= 0),
    discount_bps INTEGER NOT NULL CHECK(discount_bps BETWEEN 1 AND 10000),
    sort_order INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS recharge_plans (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    recharge_cents INTEGER NOT NULL CHECK(recharge_cents > 0),
    bonus_cents INTEGER NOT NULL CHECK(bonus_cents >= 0)
);
CREATE TABLE IF NOT EXISTS wallets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users ON DELETE CASCADE,
    cash_cents INTEGER NOT NULL DEFAULT 0 CHECK(cash_cents >= 0),
    bonus_cents INTEGER NOT NULL DEFAULT 0 CHECK(bonus_cents >= 0),
    total_recharged_cents INTEGER NOT NULL DEFAULT 0 CHECK(total_recharged_cents >= 0)
);
CREATE TABLE IF NOT EXISTS wallet_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wallet_id INTEGER NOT NULL REFERENCES wallets ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('recharge','consume','refund','adjust')),
    cash_delta_cents INTEGER NOT NULL, bonus_delta_cents INTEGER NOT NULL,
    cash_after_cents INTEGER NOT NULL, bonus_after_cents INTEGER NOT NULL,
    ref_type TEXT, ref_id INTEGER,
    note TEXT NOT NULL, created_at TEXT NOT NULL, idempotency_key TEXT,
    UNIQUE(wallet_id, kind, idempotency_key)
);
CREATE INDEX IF NOT EXISTS ledger_history ON wallet_transactions(wallet_id,id);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    stylist_id INTEGER NOT NULL REFERENCES stylists,
    service_id INTEGER NOT NULL REFERENCES services,
    service_name TEXT NOT NULL, duration_minutes INTEGER NOT NULL,
    start_at TEXT NOT NULL, end_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','confirmed','completed','cancelled')),
    list_price_cents INTEGER NOT NULL, discount_bps INTEGER NOT NULL, discount_cents INTEGER NOT NULL,
    payable_cents INTEGER NOT NULL, vip_tier_at_booking INTEGER NOT NULL,
    paid_cash_cents INTEGER NOT NULL, paid_bonus_cents INTEGER NOT NULL,
    refunded_cash_cents INTEGER NOT NULL DEFAULT 0, refunded_bonus_cents INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, cancelled_at TEXT,
    idempotency_key TEXT NOT NULL,
    UNIQUE(user_id,idempotency_key),
    CHECK(paid_cash_cents + paid_bonus_cents = payable_cents),
    CHECK(payable_cents + discount_cents = list_price_cents)
);
CREATE INDEX IF NOT EXISTS booking_dates ON bookings(start_at);
CREATE INDEX IF NOT EXISTS booking_states ON bookings(status);
CREATE TABLE IF NOT EXISTS booking_slots (
    -- 所有本地顾客共用排期 0，公开作品站的访客拥有独立排期。
    schedule INTEGER NOT NULL DEFAULT 0,
    stylist_id INTEGER NOT NULL REFERENCES stylists,
    slot_start TEXT NOT NULL,
    booking_id INTEGER NOT NULL REFERENCES bookings ON DELETE CASCADE,
    PRIMARY KEY(schedule,stylist_id,slot_start)
);
CREATE INDEX IF NOT EXISTS slot_booking ON booking_slots(booking_id);
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    action TEXT NOT NULL, target_type TEXT NOT NULL, target_id INTEGER NOT NULL,
    details TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_actors ON audit_logs(actor_id);
