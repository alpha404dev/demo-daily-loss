"""Order flow: strategy -> risk gate -> order log -> exchange. Only this module may use the exchange client.

The trading program (rules/trader-memory.md):
- start-up steps: take the one-trading-program lock, then read back the record and the orders; until
  that is done nothing is sent ("啟動中", M10). A second program waits (M8, M9).
- every order is written to the database before it is sent; if it cannot be written it is not sent (M11, M12).
- an order whose sending fails or gets no answer becomes UNKNOWN (待查) and is never resent (M14).
- if the database connection is lost nothing is sent until the program has reconnected and retaken
  the lock (M7).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import psycopg

from . import db, order_log
from .account import Account
from .exchange import ExchangeClient
from .orders import Order
from .risk import RiskGate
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
    ) -> None:
        self.exchange = exchange
        self.strategy = strategy
        self.strategy_name = strategy_name
        self.lock_retry_seconds = lock_retry_seconds
        self.out = out
        self._url = database_url
        self._connect = connect
        self.store = PgStateStore(None)
        self.gate = RiskGate(self.store)
        self.conn: psycopg.Connection | None = None
        self.ready = False
        self._ever_started = False

    # ---- start-up (design section 6, steps 1 and 2)

    def start(self, wait: bool = True, stop: threading.Event | None = None) -> bool:
        """Take the lock and read back the database. With wait, retry every lock_retry_seconds."""
        while True:
            why = self._try_start()
            if why is None:
                return True
            self.out(WAITING if why == OTHER_TRADER else f"{DB_DOWN}，等待中")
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
            pending = order_log.mark_unfinished_unknown(conn, RESTART_NOTE)
        except psycopg.Error:
            conn.close()
            return DB_DOWN
        if pending:
            self.out(f"重開時有 {len(pending)} 張單還沒走完，已標成待查：{', '.join(pending)}")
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
        results: list[Result] = []
        try:
            self._alive()
            for order in orders:
                results.append(self._place(order, account))
            self.gate.update(account)  # a stop triggers even on a round with nothing to buy
            self._alive()
        except _ConnectionLost:
            self._lost()
            results += [Result(o, sent=False, reason=DB_DOWN) for o in orders[len(results):]]
        return results

    def _place(self, order: Order, account: Account) -> Result:
        decision = self.gate.check(order, account)
        self._alive()
        if not decision.approved:
            return Result(order, sent=False, reason=decision.reason)
        coid = order_log.new_client_order_id(self.strategy_name)
        try:
            order_log.record_new(self.conn, coid, self.strategy_name, order)
        except psycopg.Error:
            self._alive()
            return Result(order, sent=False, reason=NOT_RECORDED)
        try:
            exchange_id = self.exchange.send_order(order, coid)
        except Exception as e:  # no answer or an error: it may or may not have arrived
            self._mark_quietly(coid, "UNKNOWN", f"{NO_ANSWER}：{e!r}")
            return Result(order, sent=False, reason=NO_ANSWER, client_order_id=coid, status="UNKNOWN")
        status = "SENT" if self._mark_quietly(coid, "SENT", "交易所已收到", exchange_id) else "NEW"
        return Result(order, sent=True, client_order_id=coid, status=status)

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
