"""The ledger (rules/ledger.md): every change of an asset is one row that can only be added.

Positions are never stored by hand. The database adds each ledger row to the strategy layer
(strategy_positions) and the account layer (account_positions) in the same transaction, and refuses any
position that is not the sum of its ledger rows (B1). Only the trading program writes here.

- a fill is written whole or not at all (B3), once per (symbol, trade id) (B4, B5);
- a fill is always recorded, even if a balance goes negative; a negative raises the ledger alarm,
  which blocks buys until a person clears it while nothing is negative (B9-B11, B16, B17);
- money is moved to a strategy only by an allocation instruction (B18, B19).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext

import psycopg

from . import db, order_log
from .orders import Side

UNALLOCATED = "unallocated"
QUOTES = ("USDT",)
ACCOUNT = "整個帳戶"

ALARM = "帳本異常"


@dataclass(frozen=True)
class Fill:
    """One fill as the exchange reports it."""

    symbol: str
    trade_id: str
    side: Side
    qty: Decimal
    price: Decimal
    fee_asset: str
    fee_qty: Decimal
    client_order_id: str | None = None


@dataclass(frozen=True)
class Transfer:
    """A deposit (qty > 0) or withdrawal (qty < 0) the exchange reports, with its own id."""

    transfer_id: str
    asset: str
    qty: Decimal


def _between_legs() -> None:
    """Hook for the fault drills: runs after the first leg of a fill is written, before the rest."""


def split_symbol(symbol: str) -> tuple[str, str]:
    for quote in QUOTES:
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return symbol[: -len(quote)], quote
    raise ValueError(f"unknown quote asset in {symbol!r}")


def show(q: Decimal) -> str:
    """0.002 -> '0.002', -0.002 -> '−0.002' (the minus sign the rule tables use)."""
    text = format(Decimal(q).normalize(), "f")
    return "−" + text[1:] if text.startswith("-") else text


def _exact(x) -> Decimal:
    d = Decimal(repr(x)) if isinstance(x, float) else Decimal(x)
    if not d.is_finite():
        raise ValueError(f"not a finite number: {x!r}")
    return d


def _mul(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 400
        return a * b


def _add(conn: psycopg.Connection, book: str, asset: str, qty: Decimal, kind: str, source: str, note: str = "",
         value_usdt: Decimal | None = None) -> None:
    if qty == 0:
        return
    conn.execute("INSERT INTO ledger (book, asset, qty, kind, source, note, value_usdt) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 [book, asset, qty, kind, source, note, value_usdt])


def _event(conn: psycopg.Connection, kind: str, detail: str = "", control_id: int | None = None) -> str:
    conn.execute("INSERT INTO risk_events (kind, detail, control_id) VALUES (%s, %s, %s)", [kind, detail, control_id])
    return f"通知：{kind}{'：' + detail if detail else ''}"


# ---- opening balance (B8)

def record_opening_once(conn: psycopg.Connection, balances: Callable[[], dict]) -> list[str]:
    """First start only: the exchange's balances become the opening balance, under 'unallocated'."""
    with conn.transaction():
        if conn.execute("SELECT 1 FROM risk_events WHERE kind = '起始餘額' LIMIT 1").fetchall():
            return []
        found = {asset: _exact(q) for asset, q in balances().items()}
        for asset, qty in sorted(found.items()):
            if qty < 0:
                raise ValueError(f"negative opening balance {asset} {qty}")
            _add(conn, UNALLOCATED, asset, qty, "opening", "opening")
        detail = "、".join(f"{a} {show(q)}" for a, q in sorted(found.items()) if q) or "沒有任何資產"
        conn.execute("INSERT INTO risk_events (kind, detail) VALUES ('起始餘額', %s)", [detail])
    return [f"第一次啟動，記下起始餘額：{detail}"]


def raise_alarm(conn: psycopg.Connection, detail: str) -> list[str]:
    """Something is missing from the ledger: block buys until a person clears it (as for a negative)."""
    with conn.transaction():
        conn.execute("INSERT INTO ledger_alarm (id, raised, detail) VALUES (1, true, %s) "
                     "ON CONFLICT (id) DO UPDATE SET raised = true, detail = EXCLUDED.detail, updated_at = now()",
                     [detail])
        return [_event(conn, ALARM, detail)]


# ---- fills (B2-B5, B9, B11, B12)

def record_fill(conn: psycopg.Connection, f: Fill) -> list[str]:
    """Write one fill, all of it or none of it. Returns the lines to print once it is committed."""
    base, quote = split_symbol(f.symbol)
    qty, price, fee = _exact(f.qty), _exact(f.price), _exact(f.fee_qty)
    if qty <= 0 or price <= 0 or fee < 0:
        raise ValueError(f"impossible fill {f}")
    lines: list[str] = []
    with conn.transaction():
        seen = conn.execute(
            "SELECT client_order_id, side, qty, price, fee_asset, fee_qty FROM fills WHERE symbol = %s AND trade_id = %s",
            [f.symbol, f.trade_id]).fetchall()
        if seen:
            if seen[0] != (f.client_order_id, f.side.value, qty, price, f.fee_asset, fee):
                lines.append(_event(conn, "同一成交編號內容不同", f"{f.symbol} #{f.trade_id}"))
            return lines
        order = None
        if f.client_order_id is not None:
            order = conn.execute("SELECT strategy, qty, status FROM orders WHERE client_order_id = %s",
                                 [f.client_order_id]).fetchone()
        book = order[0] if order else UNALLOCATED
        conn.execute(
            "INSERT INTO fills (symbol, trade_id, client_order_id, side, qty, price, fee_asset, fee_qty, book) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [f.symbol, f.trade_id, f.client_order_id, f.side.value, qty, price, f.fee_asset, fee, book])
        sign = 1 if f.side is Side.BUY else -1
        source = f"{f.symbol}#{f.trade_id}"
        with localcontext() as ctx:
            ctx.prec = 400  # exact: never rounded to 28 digits (review finding F6)
            base_leg, quote_leg, fee_leg = sign * qty, -sign * (qty * price), -fee
        _add(conn, book, base, base_leg, "fill", source)
        _between_legs()
        _add(conn, book, quote, quote_leg, "fill", source)
        _add(conn, book, f.fee_asset, fee_leg, "fee", source)
        if order:
            [(filled,)] = conn.execute("SELECT sum(qty) FROM fills WHERE client_order_id = %s",
                                       [f.client_order_id]).fetchall()
            status = "FILLED" if filled >= order[1] else "PARTIAL"
            if order[2] != "FILLED" and order[2] != status:
                order_log.mark(conn, f.client_order_id, status, f"成交 {source}")
        else:
            lines.append(_event(conn, "不認得的成交",
                                f"{source} {f.side.value} {show(qty)} {base}，記在 {UNALLOCATED} 名下"))
    return lines


# ---- deposits and withdrawals (recorded under 'unallocated')

def transfer_value(asset: str, qty: Decimal, prices: dict) -> Decimal | None:
    """The transfer's USDT value at today's price, fixed when it is recorded (review findings F1, F2): a coin
    that has left cannot lose money for the account, and a coin that came in counts its own losses."""
    if asset in QUOTES:
        return qty
    price = prices.get(f"{asset}USDT")
    try:
        p = _exact(price)
    except (TypeError, ValueError, ArithmeticError):
        return None
    return _mul(qty, p) if p > 0 else None


def record_transfer(conn: psycopg.Connection, t: Transfer, prices: dict | None = None) -> list[str]:
    qty = _exact(t.qty)
    kind = "deposit" if qty > 0 else "withdrawal"
    value = transfer_value(t.asset, qty, prices or {})
    with conn.transaction():
        if conn.execute("SELECT 1 FROM ledger WHERE kind IN ('deposit', 'withdrawal') AND source = %s",
                        [f"transfer:{t.transfer_id}"]).fetchall():
            return []
        _add(conn, UNALLOCATED, t.asset, qty, kind, f"transfer:{t.transfer_id}", value_usdt=value)
        lines = [f"{'入金' if qty > 0 else '出金'} {t.asset} {show(abs(qty))}"]
        if value is None:
            lines.append(_event(conn, "入出金沒有價格", f"{t.asset} {show(qty)}：今天的虧損 % 算不出來，買單先擋（資料不足）"))
    return lines


def adjust(conn: psycopg.Connection, book: str, asset: str, qty, reason: str) -> None:
    """A correction is a new row with a reason; old rows are never changed (B6). No command yet (EP08)."""
    if not reason:
        raise ValueError("a correction needs a reason")
    with conn.transaction():
        _add(conn, book, asset, _exact(qty), "adjustment", "adjustment", reason)


# ---- reading

def positions(conn: psycopg.Connection) -> dict[tuple[str, str], Decimal]:
    return {(b, a): q for b, a, q in conn.execute("SELECT book, asset, qty FROM strategy_positions").fetchall()}


def account_layer(conn: psycopg.Connection) -> dict[str, Decimal]:
    return dict(conn.execute("SELECT asset, qty FROM account_positions").fetchall())


def negatives(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT book, asset, qty FROM strategy_positions WHERE qty < 0 "
        "UNION ALL SELECT %s, asset, qty FROM account_positions WHERE qty < 0 ORDER BY 1, 2", [ACCOUNT]).fetchall()
    return [f"{b} {a} {show(q)}" for b, a, q in rows]


def alarm_raised(conn: psycopg.Connection) -> bool:
    rows = conn.execute("SELECT raised FROM ledger_alarm WHERE id = 1").fetchall()
    return bool(rows and rows[0][0])


def check_alarm(conn: psycopg.Connection) -> list[str]:
    """Any negative in any layer raises the alarm (B9, B11). It never clears by itself (B10)."""
    with conn.transaction():
        found = negatives(conn)
        if not found or alarm_raised(conn):
            return []
        detail = "、".join(found)
        conn.execute("INSERT INTO ledger_alarm (id, raised, detail) VALUES (1, true, %s) "
                     "ON CONFLICT (id) DO UPDATE SET raised = true, detail = EXCLUDED.detail, updated_at = now()",
                     [detail])
        return [_event(conn, ALARM, detail)]


def rebuild_positions(conn: psycopg.Connection) -> list[str]:
    """Start-up: a stored position that is not its ledger sum is set back to the sum (B14)."""
    with conn.transaction():
        wrong = conn.execute(
            "WITH s AS (SELECT book, asset, sum(qty) AS q FROM ledger GROUP BY book, asset) "
            "SELECT coalesce(s.book, p.book), coalesce(s.asset, p.asset), p.qty, s.q "
            "FROM s FULL JOIN strategy_positions p ON p.book = s.book AND p.asset = s.asset "
            "WHERE p.qty IS DISTINCT FROM s.q").fetchall()
        wrong_acct = conn.execute(
            "WITH s AS (SELECT asset, sum(qty) AS q FROM ledger GROUP BY asset) "
            "SELECT coalesce(s.asset, p.asset), p.qty, s.q "
            "FROM s FULL JOIN account_positions p ON p.asset = s.asset WHERE p.qty IS DISTINCT FROM s.q").fetchall()
        if not wrong and not wrong_acct:
            return []
        conn.execute("DELETE FROM strategy_positions WHERE (book, asset) NOT IN (SELECT book, asset FROM ledger)")
        conn.execute("DELETE FROM account_positions WHERE asset NOT IN (SELECT asset FROM ledger)")
        conn.execute(
            "INSERT INTO strategy_positions (book, asset, qty) SELECT book, asset, sum(qty) FROM ledger "
            "GROUP BY book, asset ON CONFLICT (book, asset) DO UPDATE SET qty = EXCLUDED.qty")
        conn.execute(
            "INSERT INTO account_positions (asset, qty) SELECT asset, sum(qty) FROM ledger "
            "GROUP BY asset ON CONFLICT (asset) DO UPDATE SET qty = EXCLUDED.qty")
        detail = "、".join([f"{b} {a} {show(old) if old is not None else '無'} → {show(new) if new is not None else '無'}"
                            for b, a, old, new in wrong]
                           + [f"{ACCOUNT} {a} {show(old) if old is not None else '無'} → {show(new) if new is not None else '無'}"
                              for a, old, new in wrong_acct])
        return [_event(conn, "部位與帳本不符，已依帳本重算", detail)]


# ---- instructions from people: allocate (B18, B19), clear the alarm (B16, B17)

def apply_controls(conn: psycopg.Connection) -> list[str]:
    lines: list[str] = []
    pending = conn.execute(
        "SELECT c.id, c.kind, c.payload FROM controls c WHERE c.kind IN ('allocate', 'clear_alarm') "
        "AND NOT EXISTS (SELECT 1 FROM risk_events e WHERE e.control_id = c.id) ORDER BY c.id").fetchall()
    for control_id, kind, payload in pending:
        try:
            with conn.transaction():
                if kind == "allocate":
                    lines += _allocate(conn, control_id, payload)
                else:
                    lines += _clear_alarm(conn, control_id)
        except psycopg.OperationalError:
            raise  # the connection or the server: try again next round
        except Exception as e:  # noqa: BLE001 - bad instruction: use it up with a notice (review finding F4)
            with conn.transaction():
                lines.append(_event(conn, "指令執行不了，已略過", f"第 {control_id} 號 {kind}：{e!r}", control_id))
    return lines


def parse_allocation(book: str, asset: str, qty: str) -> tuple[str, str, Decimal]:
    try:
        amount = Decimal(qty)
    except InvalidOperation as e:
        raise ValueError(f"數量看不懂：{qty!r}") from e
    if not amount.is_finite() or amount <= 0:
        raise ValueError("數量要大於 0")
    if not Decimal("1e-18") <= amount < Decimal("1e15") or len(amount.as_tuple().digits) > 34:
        raise ValueError("數量不合理（要在 0.000000000000000001 到 1,000,000,000,000,000 之間，最多 34 位數）")
    if not book or book == UNALLOCATED:
        raise ValueError(f"要分給一個策略，不能是 {UNALLOCATED}")
    if not asset or not asset.isalnum():
        raise ValueError(f"資產名稱看不懂：{asset!r}")
    return book, asset.upper(), amount


def _allocate(conn: psycopg.Connection, control_id: int, payload) -> list[str]:
    data = payload if isinstance(payload, dict) else json.loads(payload) if isinstance(payload, str) else None
    if not isinstance(data, dict):
        return [_event(conn, "分配指令看不懂，沒有分配", f"內容不是一組設定：{payload!r}", control_id)]
    try:
        book, asset, amount = parse_allocation(str(data.get("book", "")), str(data.get("asset", "")),
                                               str(data.get("qty", "")))
    except ValueError as e:
        return [_event(conn, "分配指令看不懂，沒有分配", str(e), control_id)]
    rows = conn.execute("SELECT qty FROM strategy_positions WHERE book = %s AND asset = %s FOR UPDATE",
                        [UNALLOCATED, asset]).fetchall()
    have = rows[0][0] if rows else Decimal(0)
    if have < amount:
        return [_event(conn, "未分配不夠，沒有分配", f"{asset} 需要 {show(amount)}，只有 {show(have)}", control_id)]
    source = f"control:{control_id}"
    _add(conn, UNALLOCATED, asset, -amount, "allocation", source)
    _add(conn, book, asset, amount, "allocation", source)
    conn.execute("INSERT INTO risk_events (kind, detail, control_id) VALUES ('分配', %s, %s)",
                 [f"{asset} {show(amount)} 從 {UNALLOCATED} 分給 {book}", control_id])
    return [f"已分配：{asset} {show(amount)} 從 {UNALLOCATED} 分給 {book}"]


def _clear_alarm(conn: psycopg.Connection, control_id: int) -> list[str]:
    found = negatives(conn)
    if found:
        return [_event(conn, "仍有負數，帳本異常未解除", "、".join(found), control_id)]
    was = alarm_raised(conn)
    conn.execute("UPDATE ledger_alarm SET raised = false, detail = '', updated_at = now() WHERE id = 1")
    return [_event(conn, "帳本異常解除" if was else "帳本異常解除（本來就沒有異常）", "人手解除", control_id)]
