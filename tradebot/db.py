"""The PostgreSQL database: connection, tables and the protections the database itself enforces.

Connection settings come from the DATABASE_URL environment variable (rules/trader-memory.md), so the
result never depends on which folder a program is started from. `docker compose up -d` starts the
database this default points at.
"""
from __future__ import annotations

import os

import psycopg

DEFAULT_URL = "postgresql://tradebot:tradebot-local@127.0.0.1:55432/tradebot"

TRADER_LOCK = 7_301_001  # advisory lock only one trading program may hold (M8)
MIGRATE_LOCK = 7_301_002  # serializes table creation between programs starting at once
RISK_LOCK = 7_301_003  # one read-then-write of the daily-loss record at a time


class DatabaseUnavailable(Exception):
    """The database cannot be reached (資料庫連不上)."""


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_URL)


def connect(url: str | None = None) -> psycopg.Connection:
    try:
        return psycopg.connect(url or database_url(), autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as e:
        raise DatabaseUnavailable(str(e).strip()) from e


SCHEMA = r"""
CREATE OR REPLACE FUNCTION tradebot_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% 只能新增，不能修改或刪除', TG_TABLE_NAME;
END $$;

-- daily-loss record (rules/daily-loss.md): one row
CREATE TABLE IF NOT EXISTS risk_state (
    id         smallint PRIMARY KEY CHECK (id = 1),
    day        date,
    baseline   numeric CHECK (baseline IS NULL OR (baseline >= 0 AND baseline < 'Infinity' AND baseline <> 'NaN')),
    stopped    boolean NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((day IS NULL) = (baseline IS NULL))
);
-- the last ledger row already reflected in the baseline: deposits and withdrawals after it adjust the
-- baseline (rules/daily-loss.md R26-R32)
-- (only when missing: ALTER TABLE takes the strongest lock even when there is nothing to add, and would make
-- the resume command wait behind a trading program that is reading the record)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = current_schema() AND table_name = 'risk_state' AND column_name = 'ledger_mark') THEN
        ALTER TABLE risk_state ADD COLUMN ledger_mark bigint CHECK (ledger_mark IS NULL OR ledger_mark >= 0);
    END IF;
END $$;

-- every change of risk_state, every applied control, every notice (只能新增)
CREATE TABLE IF NOT EXISTS risk_events (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    kind       text NOT NULL,
    detail     text NOT NULL DEFAULT '',
    control_id bigint UNIQUE,
    day        date,
    baseline   numeric,
    stopped    boolean
);

-- instructions from people to the trading program (只能新增; applied = has a risk_event)
CREATE TABLE IF NOT EXISTS controls (
    id        bigserial PRIMARY KEY,
    at        timestamptz NOT NULL DEFAULT now(),
    kind      text NOT NULL CHECK (kind IN ('resume', 'clear_alarm', 'allocate')),
    payload   jsonb NOT NULL DEFAULT '{}'::jsonb,
    issued_by text NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS orders (
    client_order_id   text PRIMARY KEY,
    strategy          text NOT NULL,
    symbol            text NOT NULL,
    side              text NOT NULL CHECK (side IN ('buy', 'sell')),
    qty               numeric NOT NULL CHECK (qty > 0 AND qty < 'Infinity'),
    status            text NOT NULL CHECK (status IN ('NEW', 'SENT', 'PARTIAL', 'FILLED', 'UNKNOWN', 'CANCELLED')),
    exchange_order_id text,
    note              text NOT NULL DEFAULT '',
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);

-- EP04 adds CANCELLED: written down but never sent, because the market data went stale in between
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'orders'::regclass AND conname = 'orders_status_check'
                   AND pg_get_constraintdef(oid) LIKE '%CANCELLED%') THEN
        ALTER TABLE orders DROP CONSTRAINT orders_status_check;
        ALTER TABLE orders ADD CONSTRAINT orders_status_check
            CHECK (status IN ('NEW', 'SENT', 'PARTIAL', 'FILLED', 'UNKNOWN', 'CANCELLED'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS order_events (
    id              bigserial PRIMARY KEY,
    client_order_id text NOT NULL REFERENCES orders,
    status          text NOT NULL,
    note            text NOT NULL,
    at              timestamptz NOT NULL DEFAULT now()
);

-- orders: only status, exchange id and note may change; every status change leaves an order event
CREATE OR REPLACE FUNCTION tradebot_orders_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'orders 不能刪除';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'NEW' THEN
            RAISE EXCEPTION '新訂單的狀態一定是 NEW';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.client_order_id, NEW.strategy, NEW.symbol, NEW.side, NEW.qty, NEW.created_at)
       IS DISTINCT FROM (OLD.client_order_id, OLD.strategy, OLD.symbol, OLD.side, OLD.qty, OLD.created_at) THEN
        RAISE EXCEPTION '訂單內容不能改，只能改狀態';
    END IF;
    IF OLD.status = 'FILLED' AND NEW.status <> 'FILLED' THEN
        RAISE EXCEPTION '全部成交的訂單不能再改狀態';
    END IF;
    IF OLD.status = 'CANCELLED' AND NEW.status <> 'CANCELLED' THEN
        RAISE EXCEPTION '沒有送出的訂單不能再改狀態';
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION tradebot_order_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO order_events (client_order_id, status, note) VALUES (NEW.client_order_id, NEW.status, NEW.note);
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER orders_guard BEFORE INSERT OR UPDATE OR DELETE ON orders
    FOR EACH ROW EXECUTE FUNCTION tradebot_orders_guard();
CREATE OR REPLACE TRIGGER orders_event AFTER INSERT OR UPDATE ON orders
    FOR EACH ROW EXECUTE FUNCTION tradebot_order_event();

-- the ledger (rules/ledger.md): every change of an asset, one row, only ever added
CREATE TABLE IF NOT EXISTS ledger (
    id     bigserial PRIMARY KEY,
    at     timestamptz NOT NULL DEFAULT now(),
    book   text NOT NULL CHECK (book <> ''),
    asset  text NOT NULL CHECK (asset <> ''),
    qty    numeric NOT NULL CHECK (qty <> 0 AND qty > '-Infinity' AND qty < 'Infinity'),
    kind   text NOT NULL CHECK (kind IN ('fill', 'fee', 'deposit', 'withdrawal', 'allocation', 'opening', 'adjustment')),
    source text NOT NULL,
    note   text NOT NULL DEFAULT '',
    -- deposits and withdrawals: their USDT value at the price when recorded (R26-R32); NULL = no price then
    value_usdt numeric CHECK (value_usdt IS NULL OR (value_usdt > '-Infinity' AND value_usdt < 'Infinity')),
    CHECK (kind <> 'adjustment' OR note <> ''),
    CHECK (value_usdt IS NULL OR kind IN ('deposit', 'withdrawal'))
);
CREATE INDEX IF NOT EXISTS ledger_book_asset ON ledger (book, asset);
CREATE UNIQUE INDEX IF NOT EXISTS ledger_one_transfer ON ledger (source) WHERE kind IN ('deposit', 'withdrawal');

-- one row per fill the exchange reported; (symbol, trade id) is the fill's number (B4, B5)
CREATE TABLE IF NOT EXISTS fills (
    symbol          text NOT NULL,
    trade_id        text NOT NULL,
    client_order_id text,
    side            text NOT NULL CHECK (side IN ('buy', 'sell')),
    qty             numeric NOT NULL CHECK (qty > 0 AND qty < 'Infinity'),
    price           numeric NOT NULL CHECK (price > 0 AND price < 'Infinity'),
    fee_asset       text NOT NULL,
    fee_qty         numeric NOT NULL CHECK (fee_qty >= 0 AND fee_qty < 'Infinity'),
    book            text NOT NULL,
    at              timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (symbol, trade_id)
);

-- positions: always the ledger sum. The database refuses any other value (B1).
CREATE TABLE IF NOT EXISTS strategy_positions (
    book  text NOT NULL,
    asset text NOT NULL,
    qty   numeric NOT NULL,
    PRIMARY KEY (book, asset)
);
CREATE TABLE IF NOT EXISTS account_positions (
    asset text PRIMARY KEY,
    qty   numeric NOT NULL
);

CREATE TABLE IF NOT EXISTS ledger_alarm (
    id         smallint PRIMARY KEY CHECK (id = 1),
    raised     boolean NOT NULL,
    detail     text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION tradebot_position_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE s numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF TG_TABLE_NAME = 'strategy_positions' THEN
            SELECT sum(qty) INTO s FROM ledger WHERE book = OLD.book AND asset = OLD.asset;
        ELSE
            SELECT sum(qty) INTO s FROM ledger WHERE asset = OLD.asset;
        END IF;
        IF s IS NOT NULL THEN
            RAISE EXCEPTION '部位只能由帳本加出來，不能直接改';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_TABLE_NAME = 'strategy_positions' THEN
        SELECT coalesce(sum(qty), 0) INTO s FROM ledger WHERE book = NEW.book AND asset = NEW.asset;
    ELSE
        SELECT coalesce(sum(qty), 0) INTO s FROM ledger WHERE asset = NEW.asset;
    END IF;
    IF NEW.qty IS DISTINCT FROM s THEN
        RAISE EXCEPTION '部位只能由帳本加出來，不能直接改';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION tradebot_ledger_to_positions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO strategy_positions (book, asset, qty)
        SELECT NEW.book, NEW.asset, sum(qty) FROM ledger WHERE book = NEW.book AND asset = NEW.asset
        ON CONFLICT (book, asset) DO UPDATE SET qty = EXCLUDED.qty;
    INSERT INTO account_positions (asset, qty)
        SELECT NEW.asset, sum(qty) FROM ledger WHERE asset = NEW.asset
        ON CONFLICT (asset) DO UPDATE SET qty = EXCLUDED.qty;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION tradebot_no_truncate_positions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '部位只能由帳本加出來，不能直接改';
END $$;

CREATE OR REPLACE TRIGGER strategy_positions_guard BEFORE INSERT OR UPDATE OR DELETE ON strategy_positions
    FOR EACH ROW EXECUTE FUNCTION tradebot_position_guard();
CREATE OR REPLACE TRIGGER account_positions_guard BEFORE INSERT OR UPDATE OR DELETE ON account_positions
    FOR EACH ROW EXECUTE FUNCTION tradebot_position_guard();
CREATE OR REPLACE TRIGGER strategy_positions_no_truncate BEFORE TRUNCATE ON strategy_positions
    FOR EACH STATEMENT EXECUTE FUNCTION tradebot_no_truncate_positions();
CREATE OR REPLACE TRIGGER account_positions_no_truncate BEFORE TRUNCATE ON account_positions
    FOR EACH STATEMENT EXECUTE FUNCTION tradebot_no_truncate_positions();
CREATE OR REPLACE TRIGGER ledger_to_positions AFTER INSERT ON ledger
    FOR EACH ROW EXECUTE FUNCTION tradebot_ledger_to_positions();
"""

APPEND_ONLY_TABLES = ["risk_events", "controls", "order_events", "ledger", "fills"]


def _append_only_sql(table: str) -> str:
    return (
        f"CREATE OR REPLACE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION tradebot_append_only();\n"
        f"CREATE OR REPLACE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION tradebot_append_only();\n"
    )


def migrate(conn: psycopg.Connection) -> None:
    """Create every table and protection if missing. Safe to run any number of times, from any program."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", [MIGRATE_LOCK])
        conn.execute(SCHEMA)
        for table in APPEND_ONLY_TABLES:
            conn.execute(_append_only_sql(table))


def try_trader_lock(conn: psycopg.Connection) -> bool:
    """Take the one-trading-program lock on this connection. False if another program holds it."""
    return bool(conn.execute("SELECT pg_try_advisory_lock(%s)", [TRADER_LOCK]).fetchone()[0])


def notice(conn: psycopg.Connection, kind: str, detail: str = "", out=print) -> None:
    """A notice for the person: a risk event plus one printed line (phone delivery is EP10)."""
    conn.execute("INSERT INTO risk_events (kind, detail) VALUES (%s, %s)", [kind, detail])
    out(f"通知：{kind}{'：' + detail if detail else ''}")
