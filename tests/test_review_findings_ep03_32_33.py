"""Failing cases found by the adversarial review of EP03 parts 3-2 (ledger) and 3-3 (deposits and
withdrawals), one test per kept finding, named after the rule row it breaks. Adapted from the reviewer's
tests (.review/ep03-32-33/); where the fix chose a different safe outcome than the reviewer expected
(F3, F4), the docstring says so."""
from __future__ import annotations

from decimal import Decimal as D

import psycopg

from tradebot import allocate as allocate_cmd
from tradebot import db
from tradebot.account import Account
from tradebot.ledger import Fill, Transfer
from tradebot.orders import Side

from fakes import at, query
from test_ledger_rules import ALARM, B_BUY, desk  # noqa: F401 - the fixture

LIMIT_HIT = "當日虧損達 3%"
NO_DATA = "資料不足"


def run(d, *orders, when, btc=50_000):
    d.plan.orders = list(orders)
    return d.t.run_once(Account(cash=0, prices={"BTCUSDT": btc}, now=when))


def risk(d):
    return query(d.url, "SELECT baseline, stopped FROM risk_state")[0]


# ---- F1 (R26): a withdrawn coin is valued when it leaves, so its later price fall is not the account's loss
def test_R26_F1_withdrawing_btc_then_its_price_falls_is_not_a_loss(desk):
    d = desk(USDT=10_000, BTC="0.1")  # 08:00 baseline 15,000
    assert risk(d)[0] == D(15_000)
    d.ex.events.append(Transfer("w-btc", "BTC", D("-0.1")))  # worth 5,000 when it leaves
    [r] = run(d, B_BUY, when=at(0, 10))
    assert r.sent is True
    [r] = run(d, B_BUY, when=at(0, 11), btc=45_000)  # no BTC left: value 10,000 = 15,000 - 5,000
    assert r.sent is True and risk(d)[1] is False


# ---- F2 (R29): a deposited coin counts its own losses after it arrived
def test_R29_F2_a_btc_deposit_that_then_loses_value_still_counts_as_a_loss(desk):
    d = desk(USDT=10_000)
    d.ex.events.append(Transfer("d-btc", "BTC", D(1)))  # worth 50,000 when it arrives
    [r] = run(d, B_BUY, when=at(0, 10))
    assert r.sent is True
    [r] = run(d, B_BUY, when=at(0, 11), btc=45_000)  # 55,000 vs adjusted 60,000: 8.3% real loss
    assert (r.sent, r.reason) == (False, LIMIT_HIT)


# ---- F3 (R29, adjusted baseline): a baseline without its ledger position
def test_R29_F3_a_record_without_its_ledger_position_is_missing_data_until_the_next_baseline(desk):
    """The reviewer expected the deposit to be counted. Which deposits a baseline already contains cannot be
    known without its ledger position, so the fix does not guess: buys wait (資料不足, no stop) until the
    next baseline. Only a record from the unreleased 3-2 build can lack it."""
    d = desk(USDT=10_000)
    d.ex.events.append(Transfer("d1", "USDT", D(500)))
    run(d, when=at(0, 10))
    query(d.url, "UPDATE risk_state SET ledger_mark = NULL")
    [r] = run(d, B_BUY, when=at(0, 11))
    assert (r.sent, r.reason) == (False, NO_DATA) and risk(d)[1] is False
    [r] = run(d, B_BUY, when=at(1, 8, 1))  # next day: new baseline with its position
    assert r.sent is True


# ---- F4 (B18, B19): an absurd allocation never stops the trading program
def test_B19_F4_an_absurd_allocation_is_refused_and_a_bad_instruction_never_crashes_a_round(desk):
    """The reviewer's 1e-20000 was accepted by the command and then crashed every round. The command now
    refuses it; an instruction that still cannot be applied (here written straight into the table) is used
    up with a notice, and trading carries on."""
    d = desk(USDT=10_000)
    assert allocate_cmd.main(["ma_cross", "USDT", "1e-20000"]) == 1
    query(d.url, "INSERT INTO controls (kind, payload) VALUES ('allocate', '{\"book\": \"ma_cross\", \"asset\": \"USDT\", \"qty\": \"1e-20000\"}')")
    query(d.url, "INSERT INTO controls (kind, payload) VALUES ('allocate', 'null')")
    for hour in (9, 10):
        [r] = run(d, B_BUY, when=at(0, hour))
        assert r.sent is True
    assert len(query(d.url, "SELECT 1 FROM risk_events WHERE kind IN ('分配指令看不懂，沒有分配', '指令執行不了，已略過')")) == 2


# ---- F5 (B9): a passing database error never drops a reported fill
def test_B9_F5_a_fill_that_hits_a_passing_database_error_is_written_next_round(desk):
    d = desk(USDT=10_000)
    query(d.url, """
        CREATE SEQUENCE t_once_seq;  -- a sequence is not rolled back: fails the first time only
        CREATE FUNCTION t_once() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF nextval('t_once_seq') = 1 THEN
                RAISE EXCEPTION 'disk full' USING ERRCODE = 'disk_full';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER t_once BEFORE INSERT ON fills FOR EACH ROW EXECUTE FUNCTION t_once();""")
    d.ex.events.append(Fill("BTCUSDT", "777", Side.BUY, D("0.001"), D(50_000), "BTC", D(0), None))
    run(d, when=at(0, 9))
    assert d.acct("BTC") == 0
    run(d, when=at(0, 10))
    assert d.acct("BTC") == D("0.001")


def test_B9_F5_a_fill_that_can_never_be_written_raises_the_ledger_alarm(desk):
    d = desk(USDT=10_000)
    d.ex.events.append(Fill("XYZ", "1", Side.BUY, D("0.001"), D(50_000), "BTC", D(0), None))  # unknown quote asset
    [r] = run(d, B_BUY, when=at(0, 9))
    assert (r.sent, r.reason) == (False, ALARM)


# ---- F6 (B2, exact decimals): the quote leg is exactly qty x price
def test_B2_F6_usdt_leg_is_exactly_qty_times_price(desk):
    d = desk(USDT=10_000)
    qty, price = D("0.0000000000000000000000000001"), D("9999999999999999999999999999999.9")
    d.ex.events.append(Fill("BTCUSDT", "900", Side.BUY, qty, price, "BTC", D(0), None))
    run(d, when=at(0, 9))
    [(leg,)] = query(d.url, "SELECT qty FROM ledger WHERE source = 'BTCUSDT#900' AND asset = 'USDT'")
    assert leg == D("-999.99999999999999999999999999999")  # 32 significant digits: 28-digit rounding would change it


def test_B19_F4_an_unexpected_error_while_applying_an_instruction_never_crashes_a_round(desk, monkeypatch):
    """The outer guard: whatever goes wrong inside one instruction (here a planted bug), the instruction is
    used up with a notice and the round carries on. (Found missing by break-it: the bad values above are
    already stopped earlier, so they never reached this guard.)"""
    from tradebot import ledger

    d = desk(USDT=10_000)

    def boom(conn, control_id, payload):
        raise RuntimeError("planted bug")

    monkeypatch.setattr(ledger, "_allocate", boom)
    assert allocate_cmd.main(["ma_cross", "USDT", "1000"]) == 0
    [r] = run(d, B_BUY, when=at(0, 9))
    assert r.sent is True
    assert query(d.url, "SELECT count(*) FROM risk_events WHERE kind = '指令執行不了，已略過'")[0][0] == 1
    [r] = run(d, B_BUY, when=at(0, 10))  # used up: not retried, no second notice
    assert r.sent is True
    assert query(d.url, "SELECT count(*) FROM risk_events WHERE kind = '指令執行不了，已略過'")[0][0] == 1
