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
    status            text NOT NULL CHECK (status IN ('NEW', 'SENT', 'PARTIAL', 'FILLED', 'UNKNOWN')),
    exchange_order_id text,
    note              text NOT NULL DEFAULT '',
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);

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
"""

APPEND_ONLY_TABLES = ["risk_events", "controls", "order_events"]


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
