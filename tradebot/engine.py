"""Order flow: strategy -> risk gate -> order log -> exchange. Only this module may use the exchange client.

The trading program (rules/trader-memory.md):
- start-up steps: take the one-trading-program lock, then read back the record and the orders; until
  that is done nothing is sent ("啟動中", M10). A second program waits (M8, M9).
- every order is written to the database before it is sent; if it cannot be written it is not sent (M11, M12).
- an order whose sending fails or gets no answer becomes UNKNOWN (待查) and is never resent (M14).
- if the database connection is lost nothing is sent until the program has reconnected and retaken
  the lock (M7).
- an exchange that does not answer within 10 seconds counts as no answer (M14).
- taking over while an order recorded by an earlier program may still be on its way: wait until it is
  10 seconds old before sending anything (open red card 17, interim choice a).

The ledger (rules/ledger.md), written only by this program:
- first start: the exchange's balances become the opening balance (B8); every start sets any stored
  position back to its ledger sum (B14) and raises the ledger alarm if anything is negative.
- every round: record the fills and transfers the exchange reported (B2-B5, B9, B12), apply allocate and
  clear-alarm instructions (B16-B19), then judge orders on the account layer of the ledger (B15).
  Only prices and the time come from the snapshot passed in.
- while the ledger alarm is raised, buys are blocked ("帳本異常"); sells go through (B9).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

import psycopg

from . import db, ledger, order_log
from .account import Account
from .exchange import ExchangeClient
from .market import CLOCK_WRONG
from .orders import Order, Side
from .risk import NO_DATA, RiskGate
from .state import PgStateStore
from .strategy import moving_average_cross

# Reasons shown to the user, worded as in rules/trader-memory.md
STARTING = "啟動中"
DB_DOWN = "資料庫連不上"
NOT_RECORDED = "訂單記不下來"
OTHER_TRADER = "另一個交易程式還在跑"
WAITING = "另一個交易程式還在跑，等待中"
NO_ANSWER = "送出時出錯或沒回應，待查"
RESTART_NOTE = "重開時未完成"
LEDGER_ALARM = ledger.ALARM
NO_BALANCES = "讀不到交易所餘額"


@dataclass(frozen=True)
class Result:
    order: Order
    sent: bool  # the exchange confirmed it received the order
    reason: str = ""
    client_order_id: str | None = None
    status: str | None = None


class _ConnectionLost(Exception):
    pass


class Trader:
    def __init__(
        self,
        exchange: ExchangeClient,
        strategy: Callable[[Account], list[Order]] = moving_average_cross,
        strategy_name: str = "ma_cross",
        database_url: str | None = None,
        lock_retry_seconds: float = 5.0,
        out: Callable[[str], object] = print,
        connect: Callable[[str | None], psycopg.Connection] = db.connect,
        send_timeout_seconds: float = 10.0,
        takeover_wait_seconds: float = 10.0,
        market_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.exchange = exchange
        self.strategy = strategy
        self.strategy_name = strategy_name
        self.lock_retry_seconds = lock_retry_seconds
        self.out = out
        self._url = database_url
        self._connect = connect
        self.store = PgStateStore(None)
        self.conn: psycopg.Connection | None = None
        self.ready = False
        self._ever_started = False
        self.send_timeout_seconds = send_timeout_seconds
        self.takeover_wait_seconds = takeover_wait_seconds
        self.gate = RiskGate(self.store, market_clock)
        self._clock_told = False
        self._market_bad = False  # so entering and leaving "資料不足" is reported once each
        self._hold_until = 0.0  # monotonic time before which nothing is sent (card 17)
        self._inbox: list = []  # fills and transfers taken from the exchange, not yet in the ledger

    # ---- start-up (design section 6, steps 1 and 2)

    def start(self, wait: bool = True, stop: threading.Event | None = None) -> bool:
        """Take the lock and read back the database. With wait, retry every lock_retry_seconds."""
        while True:
            why = self._try_start()
            if why is None:
                return True
            self.out(WAITING if why == OTHER_TRADER else f"{why}，等待中")
            if not wait:
                return False
            if stop is not None:
                if stop.wait(self.lock_retry_seconds):
                    return False
            else:
                time.sleep(self.lock_retry_seconds)

    def _try_start(self) -> str | None:
        try:
            conn = self._connect(self._url)
        except db.DatabaseUnavailable:
            return DB_DOWN
        try:
            if not db.try_trader_lock(conn):
                conn.close()
                return OTHER_TRADER
            db.migrate(conn)
            [(in_flight_age,)] = conn.execute(
                "SELECT extract(epoch FROM now() - max(created_at)) FROM orders WHERE status = 'NEW'").fetchall()
            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)
            try:
                lines = ledger.record_opening_once(conn, self.exchange.balances)  # B8
            except psycopg.Error:
                raise
            except Exception as e:  # noqa: BLE001 - the exchange did not answer: try again later
                conn.close()
                self.out(f"{NO_BALANCES}：{e!r}")
                return NO_BALANCES
            lines += ledger.rebuild_positions(conn)  # B14
            lines += ledger.check_alarm(conn)
        except psycopg.Error:
            conn.close()
            return DB_DOWN
        for line in lines:
            self.out(line)
        if pending:
            self.out(f"重開時有 {len(pending)} 張單還沒走完，已標成待查：{', '.join(pending)}")
        if in_flight_age is not None and float(in_flight_age) < self.takeover_wait_seconds:
            wait = self.takeover_wait_seconds - max(0.0, float(in_flight_age))
            self._hold_until = time.monotonic() + wait
            self.out(f"上一個交易程式可能還有單在路上，等 {wait:.0f} 秒再下單")
        self.conn = conn
        self.store.conn = conn
        self.ready = True
        self._ever_started = True
        return None

    def close(self) -> None:
        """Stop: the database connection ends and the lock is released with it."""
        self.ready = False
        self.store.conn = None
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    abandon = close  # in tests: the program is killed; its connection simply drops

    # ---- one round

    def run_once(self, account: Account) -> list[Result]:
        """Strategy -> risk gate -> order log -> exchange. Orders never skip the gate or the log."""
        orders = list(self.strategy(account))
        if not self.ready:
            if not self._ever_started:
                return [Result(o, sent=False, reason=STARTING) for o in orders]
            why = self._try_start()  # reconnect after a lost connection, lock first (M7)
            if why is not None:
                return [Result(o, sent=False, reason=why) for o in orders]
        if time.monotonic() < self._hold_until:  # card 17: an earlier order may still be on its way
            return [Result(o, sent=False, reason=STARTING) for o in orders]
        results: list[Result] = []
        try:
            self._alive()
            self._book_keeping(self.gate.usable_prices(account))  # never value a deposit at an old price
            account = self._ledger_account(account)  # B15: holdings from the ledger, prices from outside
            self._report_market(orders, account)
            for order in orders:
                results.append(self._place(order, account))
            self.gate.update(account)  # a stop triggers even on a round with nothing to buy
            self._alive()
        except _ConnectionLost:
            self._lost()
            results += [Result(o, sent=False, reason=DB_DOWN) for o in orders[len(results):]]
        return results

    # ---- the ledger

    def _book_keeping(self, prices: dict) -> None:
        """Record what the exchange reported, apply people's instructions, raise the alarm on a negative."""
        try:
            self._inbox += list(self.exchange.take_events())
        except Exception as e:  # noqa: BLE001 - nothing new this round; never lose what is already in the inbox
            self.out(f"這一輪讀不到交易所的回報：{e!r}")
        while self._inbox:
            event = self._inbox[0]
            try:
                if isinstance(event, ledger.Fill):
                    lines = ledger.record_fill(self.conn, event)
                else:
                    lines = ledger.record_transfer(self.conn, event, prices)
            except psycopg.OperationalError as e:
                # connection lost, disk full, cancelled, deadlock...: keep it and try again next round (review F5)
                self._alive()
                self._print([self._quiet_notice("回報這一輪記不下來，下一輪再試", f"{event!r}：{e!r}")])
                break
            except (psycopg.Error, ValueError, ArithmeticError) as e:
                # can never be written as reported: the ledger now misses it, so block buys until a person looks
                self._alive()
                lines = ledger.raise_alarm(self.conn, f"交易所的回報記不進帳本：{event!r}：{e!r}")
            self._inbox.pop(0)
            self._print(lines)
        try:
            self._print(ledger.apply_controls(self.conn))
            self._print(ledger.check_alarm(self.conn))
        except psycopg.Error as e:  # a passing database error: try again next round, never crash the round
            self._alive()
            self._print([self._quiet_notice("帳本檢查這一輪做不完，下一輪再試", repr(e))])

    def _ledger_account(self, market: Account) -> Account:
        layer = ledger.account_layer(self.conn)
        cash = layer.pop("USDT", Decimal(0))
        held = {f"{asset}USDT": qty for asset, qty in layer.items() if qty != 0}
        return Account(cash=cash, positions=held, prices=dict(market.prices), now=market.now, market=market.market)

    def _report_market(self, orders: list[Order], account: Account) -> None:
        if account.market is None:
            return
        symbols = {o.symbol for o in orders} | set(account.prices) or {"行情"}  # nothing at all yet: "還沒收到價格"
        problems = [p for s in sorted(symbols) if (p := self.gate.market_problem(s, account)) is not None]
        if problems and not self._market_bad:
            self._print([self._quiet_notice("資料不足", f"{problems[0]}；不准買，賣出照常")])
            self._clock_told = CLOCK_WRONG in problems
        elif CLOCK_WRONG in problems and not self._clock_told:  # K15: must be said even when already blocked
            self._print([self._quiet_notice("資料不足", f"{CLOCK_WRONG}；不准買，賣出照常")])
            self._clock_told = True
        elif self._market_bad and not problems:
            self._print([self._quiet_notice("行情恢復", "價格是新的，走勢也補齊了")])
        else:
            return
        self._market_bad = bool(problems)

    def _alarm(self) -> bool:
        try:
            return ledger.alarm_raised(self.conn)
        except psycopg.Error:
            self._alive()
            return True  # cannot tell: treat as raised

    def _quiet_notice(self, kind: str, detail: str) -> str:
        try:
            self.conn.execute("INSERT INTO risk_events (kind, detail) VALUES (%s, %s)", [kind, detail])
        except psycopg.Error:
            self._alive()
        return f"通知：{kind}：{detail}"

    def _print(self, lines: list[str]) -> None:
        for line in lines:
            self.out(line)

    # ---- one order

    def _place(self, order: Order, account: Account) -> Result:
        decision = self.gate.check(order, account)
        self._alive()
        if order.side is Side.BUY and self._alarm():  # B9-B11: buys wait until a person clears it
            return Result(order, sent=False, reason=LEDGER_ALARM)
        if not decision.approved:
            return Result(order, sent=False, reason=decision.reason)
        coid = order_log.new_client_order_id(self.strategy_name)
        try:
            order_log.record_new(self.conn, coid, self.strategy_name, order)
        except psycopg.Error:
            self._alive()
            return Result(order, sent=False, reason=NOT_RECORDED)
        if order.side is Side.BUY and self.gate.market_problem(order.symbol, account) is not None:
            # writing it down took long enough for the price to go stale; it never left, so there is nothing to look up
            self._mark_quietly(coid, "CANCELLED", "送出前行情已過期，沒有送出")
            return Result(order, sent=False, reason=NO_DATA, client_order_id=coid, status="CANCELLED")
        try:
            exchange_id = self._send(order, coid)
        except Exception as e:  # no answer or an error: it may or may not have arrived
            self._mark_quietly(coid, "UNKNOWN", f"{NO_ANSWER}：{e!r}")
            return Result(order, sent=False, reason=NO_ANSWER, client_order_id=coid, status="UNKNOWN")
        status = "SENT" if self._mark_quietly(coid, "SENT", "交易所已收到", exchange_id) else "NEW"
        return Result(order, sent=True, client_order_id=coid, status=status)

    def _send(self, order: Order, coid: str) -> str:
        """Send with a deadline: no answer within send_timeout_seconds counts as no answer (M14).
        A late answer is ignored; the order stays 待查."""
        box: dict = {}

        def call() -> None:
            try:
                box["id"] = self.exchange.send_order(order, coid)
            except BaseException as e:  # noqa: BLE001 - handed back to the caller below
                box["error"] = e

        worker = threading.Thread(target=call, daemon=True, name=f"send {coid}")
        worker.start()
        worker.join(self.send_timeout_seconds)
        if worker.is_alive():
            raise TimeoutError(f"交易所 {self.send_timeout_seconds:g} 秒沒有回應")
        if "error" in box:
            raise box["error"]
        return box["id"]

    def _mark_quietly(self, coid: str, status: str, note: str, exchange_id: str | None = None) -> bool:
        """Update an order's status. If the database is gone the order stays as recorded and the
        next start marks it UNKNOWN; never resend."""
        try:
            order_log.mark(self.conn, coid, status, note, exchange_id)
            return True
        except psycopg.Error:
            return False

    def _alive(self) -> None:
        if self.conn is None or self.conn.closed or self.conn.broken:
            raise _ConnectionLost()
        try:
            self.conn.execute("SELECT 1")
        except psycopg.Error as e:
            raise _ConnectionLost() from e

    def _lost(self) -> None:
        self.ready = False
        self.store.conn = None
        if self.conn is not None:
            try:
                self.conn.close()
            except psycopg.Error:
                pass
            self.conn = None
