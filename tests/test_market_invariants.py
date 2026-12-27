"""The "never" lines of rules/market-data.md against random event sequences, judged by an independent model."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hypothesis import given, seed, strategies as st

from tradebot.market import MarketData
from tradebot.orders import Order, Side
from tradebot.risk import RiskGate
from tradebot.state import DailyState

T0 = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)


class Memory:
    """A daily-loss record that is fine, so only market data can block. `stopped` can be set."""

    def __init__(self, stopped):
        self.state = DailyState(day=T0.date(), baseline=1000, stopped=stopped, mark=0)

    def locked(self):
        from contextlib import nullcontext
        return nullcontext()

    def load(self): return self.state
    def save(self, s, applied_controls=()): self.state = s
    def pending_resumes(self): return ()
    def ledger_mark(self): return 0
    def transfers_since(self, _m): return 0


event = st.one_of(
    st.tuples(st.just("wait"), st.integers(0, 200)),
    st.tuples(st.just("trade"), st.integers(-3, 90)),  # seconds old when it arrives (negative: ahead of our clock)
    st.tuples(st.just("bars"), st.integers(0, 6), st.integers(1, 4)),  # minutes back, how many
    st.tuples(st.just("fill"),),
)


@seed(20261227)
@given(network=st.sampled_from(["production", "testnet"]), stopped=st.booleans(), events=st.lists(event, max_size=25))
def test_inv_no_buy_on_old_price_or_gap_and_sells_always_pass(network, stopped, events):
    limit = {"production": 10, "testnet": 30}[network]
    m, now, newest = MarketData(network), T0, None
    m.add_bars([(T0 - timedelta(minutes=i), 1, 1, 1, 1) for i in range(5, 0, -1)])
    have = {T0 - timedelta(minutes=i) for i in range(5, 0, -1)}
    store = Memory(stopped)
    gate = RiskGate(store, monotonic=lambda: 0.0)
    for e in events:
        if e[0] == "wait":
            now += timedelta(seconds=e[1])
        elif e[0] == "trade":
            made = now - timedelta(seconds=e[1])
            m.on_trade(100, made)
            newest = made if newest is None else max(newest, made)
        else:
            this_minute = now.replace(second=0)
            back, n = (e[1], e[2]) if e[0] == "bars" else (int((now - T0).total_seconds() // 60) + 1, 10_000)
            new = [t for i in range(n) if (t := this_minute - timedelta(minutes=back - i)) < this_minute and t >= T0 - timedelta(minutes=5)]
            m.add_bars([(t, 1, 1, 1, 1) for t in new])
            have |= set(new)
        snap = m.snapshot(now)
        object.__setattr__(snap.market, "taken", 0.0)
        snap.cash = 1000
        buy = gate.check(Order("BTCUSDT", Side.BUY, 1), snap)
        assert gate.check(Order("BTCUSDT", Side.SELL, 1), snap).approved
        fresh = newest is not None and -1 <= (now - newest).total_seconds() <= limit
        # every bar that closed at least 10 seconds ago must be here
        closed, t = [], T0 - timedelta(minutes=5)
        while t + timedelta(seconds=70) <= now:
            closed.append(t)
            t += timedelta(minutes=1)
        assert buy.approved == (fresh and set(closed) <= have and not stopped)
        assert store.state.stopped is stopped  # market data coming or going never lifts (or causes) a stop here
