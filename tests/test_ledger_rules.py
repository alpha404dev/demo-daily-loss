"""One test per row of rules/ledger.md (B1-B19). Expected values are copied from the table.
BTC is 50,000 USDT in every example."""
from __future__ import annotations

from decimal import Decimal as D

import psycopg
import pytest

from tradebot import allocate as allocate_cmd
from tradebot import clear_alarm as clear_cmd
from tradebot import db, ledger
from tradebot import resume as resume_cmd
from tradebot.account import Account
from tradebot.engine import Trader
from tradebot.ledger import Fill, Transfer
from tradebot.orders import Order, Side

from fakes import Crash, FakeExchange, Plan, at, query

PRICE = 50_000
ALARM = "帳本異常"
B_BUY = Order("BTCUSDT", Side.BUY, 0.01)
B_SELL = Order("BTCUSDT", Side.SELL, 0.01)


def market(when=None, snapshot_cash=0) -> Account:
    """What comes from outside: prices and the time (and a stale cash figure the program must ignore)."""
    return Account(cash=snapshot_cash, prices={"BTCUSDT": PRICE}, now=when or at(0, 9))


class Desk:
    """The trading program on a fake exchange, plus ways to look at the ledger."""

    def __init__(self, url, balances):
        self.url, self.ex, self.plan, self.lines = url, FakeExchange(balances), Plan(), []
        self.t = None
        self.restart()

    def restart(self):
        if self.t is not None:
            self.t.close()
        self.t = Trader(self.ex, strategy=self.plan, database_url=self.url, out=self.lines.append)
        assert self.t.start(wait=False)

    def round(self, *orders, when=None, snapshot_cash=0):
        self.plan.orders = list(orders)
        return self.t.run_once(market(when, snapshot_cash))

    def report(self, trade_id, side, qty, fee_asset="BTC", fee="0", coid="last", price=PRICE):
        if coid == "last":
            coid = self.ex.received[-1][0]
        self.ex.events.append(Fill("BTCUSDT", str(trade_id), side, D(str(qty)), D(str(price)), fee_asset, D(fee), coid))

    def pos(self, book, asset):
        rows = query(self.url, "SELECT qty FROM strategy_positions WHERE book = %s AND asset = %s", [book, asset])
        return rows[0][0] if rows else D(0)

    def acct(self, asset):
        rows = query(self.url, "SELECT qty FROM account_positions WHERE asset = %s", [asset])
        return rows[0][0] if rows else D(0)

    def ledger_rows(self, where="true", params=None):
        return query(self.url, f"SELECT book, asset, qty, kind FROM ledger WHERE {where} ORDER BY id", params)

    def events(self, kind):
        return [r[0] for r in query(self.url, "SELECT detail FROM risk_events WHERE kind = %s ORDER BY id", [kind])]

    def close(self):
        self.t.close()


@pytest.fixture
def desk(db_url):
    made = []

    def make(**balances):
        assert resume_cmd.main([]) == 0  # first use
        d = Desk(db_url, {a: D(str(q)) for a, q in balances.items()})
        d.round(when=at(0, 8))  # 08:00: today's baseline
        made.append(d)
        return d

    yield make
    for d in made:
        d.close()


def allocate(d, book, asset, qty):
    assert allocate_cmd.main([book, asset, str(qty)]) == 0
    d.round()


def b2_fill(d, trade_id="123"):
    """The B2 fill: ma_cross buys 0.01 BTC at 50,000, fee 0.00001 BTC."""
    [r] = d.round(B_BUY)
    assert r.sent, r
    d.report(trade_id, Side.BUY, "0.01", "BTC", "0.00001")
    d.round()
    return r.client_order_id


def status(url, coid):
    return query(url, "SELECT status FROM orders WHERE client_order_id = %s", [coid])[0][0]


# ---- B1
def test_B1_positions_only_from_the_ledger(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    [r] = d.round(B_BUY)
    d.report("1", Side.BUY, "0.01")
    d.round()
    assert d.pos("ma_cross", "BTC") == D("0.01")
    before = len(d.ledger_rows())
    for sql in ("UPDATE strategy_positions SET qty = 1 WHERE book = 'ma_cross' AND asset = 'BTC'",
                "UPDATE account_positions SET qty = 1 WHERE asset = 'BTC'",
                "INSERT INTO strategy_positions VALUES ('ma_cross', 'ETH', 5)",
                "DELETE FROM strategy_positions WHERE book = 'ma_cross' AND asset = 'BTC'",
                "TRUNCATE strategy_positions"):
        with pytest.raises(psycopg.Error, match="部位只能由帳本加出來"):
            query(d.url, sql)
    assert d.pos("ma_cross", "BTC") == D("0.01")
    assert len(d.ledger_rows()) == before


# ---- B2
def test_B2_a_fill_is_written_to_both_layers(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    un_before = (d.pos("unallocated", "USDT"), d.pos("unallocated", "BTC"))
    acct_before = (d.acct("USDT"), d.acct("BTC"))
    coid = b2_fill(d)
    assert d.ledger_rows("source = 'BTCUSDT#123'") == [
        ("ma_cross", "BTC", D("0.01"), "fill"), ("ma_cross", "USDT", D("-500"), "fill"),
        ("ma_cross", "BTC", D("-0.00001"), "fee")]
    assert (d.pos("ma_cross", "BTC"), d.pos("ma_cross", "USDT") - 1000) == (D("0.00999"), D("-500"))
    assert (d.acct("BTC") - acct_before[1], d.acct("USDT") - acct_before[0]) == (D("0.00999"), D("-500"))
    assert (d.pos("unallocated", "USDT"), d.pos("unallocated", "BTC")) == un_before
    assert status(d.url, coid) == "FILLED"


# ---- B3
def test_B3_a_fill_is_all_or_nothing(desk, monkeypatch):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    [r] = d.round(B_BUY)
    before = (len(d.ledger_rows()), d.pos("ma_cross", "BTC"), d.pos("ma_cross", "USDT"), d.acct("BTC"), d.acct("USDT"))

    def killed():
        raise Crash("killed after the BTC leg, before the USDT leg")

    monkeypatch.setattr(ledger, "_between_legs", killed)
    d.report("123", Side.BUY, "0.01", "BTC", "0.00001")
    with pytest.raises(Crash):
        d.round()
    d.t.abandon()
    monkeypatch.setattr(ledger, "_between_legs", lambda: None)
    d.t = None
    d.restart()
    assert d.ledger_rows("source = 'BTCUSDT#123'") == []
    assert query(d.url, "SELECT count(*) FROM fills")[0][0] == 0
    assert (len(d.ledger_rows()), d.pos("ma_cross", "BTC"), d.pos("ma_cross", "USDT"), d.acct("BTC"), d.acct("USDT")) == before
    assert "FILLED" not in [s for (s,) in query(d.url, "SELECT status FROM order_events WHERE client_order_id = %s",
                                                [r.client_order_id])]


# ---- B4
def test_B4_the_same_fill_is_recorded_once(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    coid = b2_fill(d)
    snapshot = (len(d.ledger_rows()), d.pos("ma_cross", "BTC"), d.acct("BTC"), d.acct("USDT"))
    d.report("123", Side.BUY, "0.01", "BTC", "0.00001", coid=coid)
    d.round()
    assert (len(d.ledger_rows()), d.pos("ma_cross", "BTC"), d.acct("BTC"), d.acct("USDT")) == snapshot
    d.restart()
    d.report("123", Side.BUY, "0.01", "BTC", "0.00001", coid=coid)
    d.round()
    assert (len(d.ledger_rows()), d.pos("ma_cross", "BTC"), d.acct("BTC"), d.acct("USDT")) == snapshot


# ---- B5
def test_B5_same_number_different_content_keeps_the_first_and_tells_you(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    [r] = d.round(B_BUY)
    d.report("123", Side.BUY, "0.01")
    d.round()
    snapshot = (len(d.ledger_rows()), d.pos("ma_cross", "BTC"))
    d.report("123", Side.BUY, "0.02", coid=r.client_order_id)
    [r2] = d.round(B_BUY)
    assert (len(d.ledger_rows()), d.pos("ma_cross", "BTC")) == snapshot
    assert d.events("同一成交編號內容不同") == ["BTCUSDT #123"]
    assert r2.sent is True  # not blocked


# ---- B6
def test_B6_old_rows_never_change_corrections_are_new_rows(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    b2_fill(d)
    first = d.ledger_rows("source = 'BTCUSDT#123'")
    with db.connect(d.url) as conn:
        ledger.adjust(conn, "ma_cross", "BTC", D("-0.001"), "多記")
    assert d.ledger_rows("kind = 'adjustment'") == [("ma_cross", "BTC", D("-0.001"), "adjustment")]
    assert d.ledger_rows("source = 'BTCUSDT#123'") == first
    assert d.pos("ma_cross", "BTC") == D("0.00899")
    for sql in ("UPDATE ledger SET qty = 0.02 WHERE source = 'BTCUSDT#123' AND kind = 'fill' AND asset = 'BTC'",
                "DELETE FROM ledger WHERE source = 'BTCUSDT#123'", "TRUNCATE ledger CASCADE",
                "UPDATE fills SET qty = 1", "DELETE FROM fills"):
        with pytest.raises(psycopg.Error, match="只能新增"):
            query(d.url, sql)
    with db.connect(d.url) as conn, pytest.raises(ValueError):
        ledger.adjust(conn, "ma_cross", "BTC", D("-0.001"), "")  # a correction needs a reason


# ---- B7
def test_B7_both_layers_agree_and_allocation_keeps_the_account_total(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    assert (d.pos("unallocated", "USDT"), d.pos("ma_cross", "USDT"), d.acct("USDT")) == (9000, 1000, 10_000)
    b2_fill(d)
    assert (d.pos("unallocated", "USDT"), d.pos("ma_cross", "USDT"), d.acct("USDT")) == (9000, 500, 9500)
    assert (d.pos("unallocated", "BTC"), d.pos("ma_cross", "BTC"), d.acct("BTC")) == (0, D("0.00999"), D("0.00999"))


# ---- B8
def test_B8_opening_balance_once(db_url):
    assert resume_cmd.main([]) == 0
    d = Desk(db_url, {"USDT": D(10_000), "BTC": D("0.05")})
    assert sorted(d.ledger_rows("kind = 'opening'")) == [("unallocated", "BTC", D("0.05"), "opening"),
                                                         ("unallocated", "USDT", D(10_000), "opening")]
    d.restart()
    d.ex.balance = {"USDT": D(99_999)}  # whatever the exchange says now, the opening is not written again
    d.restart()
    assert len(d.ledger_rows("kind = 'opening'")) == 2
    d.close()


# ---- B9
def _b9(desk):
    d = desk(USDT=10_000, BTC="0.05")
    allocate(d, "ma_cross", "BTC", "0.008")
    [r] = d.round(B_SELL)
    assert r.sent
    d.report("200", Side.SELL, "0.01", "USDT", "0")
    return d


def test_B9_a_fill_is_always_recorded_a_negative_blocks_buys_not_sells(desk):
    d = _b9(desk)
    small_sell = Order("BTCUSDT", Side.SELL, 0.001)
    buy, sell = d.round(B_BUY, small_sell)
    assert (d.pos("ma_cross", "BTC"), d.pos("ma_cross", "USDT")) == (D("-0.002"), D(500))
    assert (buy.sent, buy.reason) == (False, ALARM)
    assert sell.sent is True
    assert d.events(ALARM) == ["ma_cross BTC −0.002"]
    assert "通知：帳本異常：ma_cross BTC −0.002" in d.lines


# ---- B10
def test_B10_the_alarm_does_not_clear_by_itself(desk):
    d = _b9(desk)
    d.round()
    with db.connect(d.url) as conn:
        ledger.adjust(conn, "ma_cross", "BTC", D("0.002"), "漏記")
    assert ledger.negatives(db.connect(d.url)) == []
    [r] = d.round(B_BUY)
    assert (r.sent, r.reason) == (False, ALARM)


# ---- B11
def test_B11_buying_without_money_allocated_is_an_alarm_too(desk):
    d = desk(USDT=10_000)
    [r] = d.round(B_BUY)
    assert r.sent
    d.report("300", Side.BUY, "0.01")
    [r2] = d.round(B_BUY)
    assert (d.pos("ma_cross", "USDT"), d.pos("ma_cross", "BTC"), d.acct("USDT")) == (D(-500), D("0.01"), D(9500))
    assert (r2.sent, r2.reason) == (False, ALARM)


# ---- B12
def test_B12_a_fill_with_no_known_order_goes_to_unallocated(desk):
    d = desk(USDT=10_000)
    d.report("400", Side.BUY, "0.001", coid=None)
    d.round()
    assert (d.pos("unallocated", "BTC"), d.pos("unallocated", "USDT")) == (D("0.001"), D(9950))
    assert len(d.events("不認得的成交")) == 1
    d.report("401", Side.BUY, "0.001", coid="someone-else-1")  # an order number we never made
    d.round()
    assert d.pos("unallocated", "BTC") == D("0.002") and len(d.events("不認得的成交")) == 2


# ---- B13
def test_B13_after_a_restart_everything_is_the_same(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    coid = b2_fill(d)
    before = (d.ledger_rows(), query(d.url, "SELECT * FROM strategy_positions ORDER BY 1, 2"),
              query(d.url, "SELECT * FROM account_positions ORDER BY 1"), status(d.url, coid))
    d.restart()
    after = (d.ledger_rows(), query(d.url, "SELECT * FROM strategy_positions ORDER BY 1, 2"),
             query(d.url, "SELECT * FROM account_positions ORDER BY 1"), status(d.url, coid))
    assert after == before
    sums = query(d.url, "SELECT book, asset, sum(qty) FROM ledger GROUP BY 1, 2 ORDER BY 1, 2")
    assert [(b, a, q) for b, a, q in after[1]] == sums


# ---- B14
def test_B14_a_wrong_position_is_set_back_to_the_ledger_at_start(desk):
    d = desk(USDT=10_000)
    allocate(d, "ma_cross", "USDT", 1000)
    b2_fill(d)
    with psycopg.connect(d.url, autocommit=True) as conn:  # someone gets around the protection
        conn.execute("SET session_replication_role = replica")
        conn.execute("UPDATE strategy_positions SET qty = 1 WHERE book = 'ma_cross' AND asset = 'BTC'")
    assert d.pos("ma_cross", "BTC") == 1
    d.restart()
    assert d.pos("ma_cross", "BTC") == D("0.00999")
    assert d.events("部位與帳本不符，已依帳本重算") == ["ma_cross BTC 1 → 0.00999"]
    [r] = d.round(B_BUY)
    assert r.sent is True


# ---- B15
def test_B15_daily_loss_uses_the_account_layer_of_the_ledger(desk):
    d = desk(USDT=10_000)  # baseline 10,000 at 08:00
    with db.connect(d.url) as conn:
        ledger.adjust(conn, "unallocated", "USDT", D(-300), "測試：帳戶只剩 9,700")
    [r] = d.round(B_BUY, snapshot_cash=10_000)  # the snapshot still says 10,000
    assert (r.sent, r.reason) == (False, "當日虧損達 3%")
    assert query(d.url, "SELECT baseline, stopped FROM risk_state")[0] == (D(10_000), True)


# ---- B16
def test_B16_a_person_clears_the_alarm(desk):
    d = _b9(desk)
    d.round()
    with db.connect(d.url) as conn:
        ledger.adjust(conn, "ma_cross", "BTC", D("0.002"), "漏記")
    assert clear_cmd.main([]) == 0
    [r] = d.round(B_BUY)
    assert query(d.url, "SELECT count(*) FROM controls WHERE kind = 'clear_alarm'")[0][0] == 1
    assert d.events("帳本異常解除") == ["人手解除"]
    assert r.sent is True


# ---- B17
def test_B17_cannot_clear_while_something_is_negative(desk):
    d = _b9(desk)
    d.round()
    assert clear_cmd.main([]) == 0
    [r] = d.round(B_BUY)
    assert d.events("仍有負數，帳本異常未解除") == ["ma_cross BTC −0.002"]
    assert (r.sent, r.reason) == (False, ALARM)


# ---- B18
def test_B18_allocate_with_a_one_line_command(desk):
    d = desk(USDT=10_000)
    assert allocate_cmd.main(["ma_cross", "USDT", "1000"]) == 0
    d.round()
    assert query(d.url, "SELECT count(*) FROM controls WHERE kind = 'allocate'")[0][0] == 1
    assert d.ledger_rows("kind = 'allocation'") == [("unallocated", "USDT", D(-1000), "allocation"),
                                                    ("ma_cross", "USDT", D(1000), "allocation")]
    assert d.acct("USDT") == 10_000
    d.round()
    d.restart()
    d.round()
    assert len(d.ledger_rows("kind = 'allocation'")) == 2


# ---- B19
def test_B19_not_enough_unallocated_means_no_allocation(desk):
    d = desk(USDT=500)
    before = len(d.ledger_rows())
    assert allocate_cmd.main(["ma_cross", "USDT", "1000"]) == 0
    d.round()
    assert len(d.ledger_rows()) == before
    assert d.events("未分配不夠，沒有分配") == ["USDT 需要 1000，只有 500"]


# ---- deposits and withdrawals land under 'unallocated' once each (used by rules/daily-loss.md R26-R32)
def test_transfers_are_recorded_once_under_unallocated(desk):
    d = desk(USDT=10_000)
    d.ex.events += [Transfer("w1", "USDT", D(-300)), Transfer("w1", "USDT", D(-300)), Transfer("d1", "USDT", D(500))]
    d.round()
    assert d.ledger_rows("kind IN ('deposit', 'withdrawal')") == [("unallocated", "USDT", D(-300), "withdrawal"),
                                                                 ("unallocated", "USDT", D(500), "deposit")]
