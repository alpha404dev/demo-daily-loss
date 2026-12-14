"""Orders in the database (rules/trader-memory.md M11-M15).

Every order is written as NEW before it is sent. Its status may change; each change leaves an
order event (the database adds it, see db.py). Unfinished orders become UNKNOWN (待查) on restart.
"""
from __future__ import annotations

import uuid

import psycopg

from .orders import Order

UNFINISHED = ("NEW", "SENT", "PARTIAL")


def new_client_order_id(strategy: str) -> str:
    """Our own order number, sent to the exchange with the order (at most 36 characters for Binance)."""
    return f"{strategy}-{uuid.uuid4().hex[:20]}"


def record_new(conn: psycopg.Connection, client_order_id: str, strategy: str, order: Order) -> None:
    conn.execute(
        "INSERT INTO orders (client_order_id, strategy, symbol, side, qty, status, note) "
        "VALUES (%s, %s, %s, %s, %s, 'NEW', '記下，準備送出')",
        [client_order_id, strategy, order.symbol, order.side.value, _qty(order.qty)],
    )


def mark(conn: psycopg.Connection, client_order_id: str, status: str, note: str,
         exchange_order_id: str | None = None) -> None:
    conn.execute(
        "UPDATE orders SET status = %s, note = %s, exchange_order_id = COALESCE(%s, exchange_order_id) "
        "WHERE client_order_id = %s",
        [status, note, None if exchange_order_id is None else str(exchange_order_id), client_order_id],
    )


def mark_unfinished_unknown(conn: psycopg.Connection, note: str) -> list[str]:
    """Restart: nobody knows what happened to these at the exchange (checking them is EP07)."""
    rows = conn.execute(
        "UPDATE orders SET status = 'UNKNOWN', note = %s WHERE status = ANY(%s) RETURNING client_order_id",
        [note, list(UNFINISHED)],
    ).fetchall()
    return [r[0] for r in rows]


def _qty(qty) -> str:
    """The quantity as written (0.1 stays 0.1), never a binary float."""
    return repr(qty) if isinstance(qty, float) else str(qty)
