"""Fault drill with real processes and a real PostgreSQL (rules/trader-memory.md, EP03 part 3-1).

Each scenario runs tests/drill_trader.py as a separate operating-system process, hurts it the way the
real world does (SIGKILL at the worst moment, a second copy started at the same time, the database
stopped mid-run, the database container removed), then compares the fake exchange's own record (a
file the exchange writes) with what the database says.
"""
from __future__ import annotations

import json
import os
import random
import socket
import subprocess
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from tradebot import resume as resume_cmd

from fakes import query

ROOT = Path(__file__).resolve().parent.parent
DRILL = [sys.executable, str(ROOT / "tests" / "drill_trader.py")]
REPEATS = int(os.environ.get("DRILL_REPEATS", "20"))
WAITING = "另一個交易程式還在跑，等待中"


def run_trader(url, log, *args, timeout=60, **kw):
    env = dict(os.environ, DATABASE_URL=url)
    return subprocess.run([*DRILL, "--exchange-log", str(log), *args], env=env, capture_output=True, text=True,
                          timeout=timeout, **kw)


def exchange_record(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


@pytest.fixture
def first_use(db_url):
    assert resume_cmd.main([]) == 0
    return db_url


@pytest.mark.parametrize("rep", range(REPEATS))
@pytest.mark.parametrize("where", ["after_record", "after_send"])
def test_drill_killed_between_recording_and_the_exchange(first_use, tmp_path, where, rep):
    """SIGKILL right before the order reaches the exchange, or right after it did but before the
    database heard. After a restart: the order is 待查, nothing is resent, new orders still work."""
    url, log = first_use, tmp_path / "exchange.jsonl"
    n = random.Random(f"{where}{rep}").randint(1, 5)
    killed = run_trader(url, log, "--rounds", "10", "--kill-at", f"{where}:{n}")
    assert killed.returncode == -9, killed.stderr
    sent = exchange_record(log)
    assert len(sent) == (n - 1 if where == "after_record" else n)
    rows = query(url, "SELECT client_order_id, status FROM orders ORDER BY created_at")
    assert len(rows) == n  # every order the exchange saw (and the one in flight) is in the database
    assert {r["coid"] for r in sent} <= {c for c, _ in rows}  # nothing reached the exchange unrecorded
    in_flight = rows[-1][0]
    assert rows[-1][1] == "NEW"

    # open red card 17: the restarted program waits until the in-flight order is old enough (0.5 s here, 10 s by default)
    again = run_trader(url, log, "--rounds", "40", "--interval", "0.05", "--takeover-wait", "0.5")
    assert again.returncode == 0, again.stderr
    assert "還沒走完，已標成待查" in again.stdout
    assert "上一個交易程式可能還有單在路上" in again.stdout
    after = dict(query(url, "SELECT client_order_id, status FROM orders"))
    assert after[in_flight] == "UNKNOWN"
    assert query(url, "SELECT note FROM orders WHERE client_order_id = %s", [in_flight]) == [("重開時未完成",)]
    coids = [r["coid"] for r in exchange_record(log)]
    assert len(coids) == len(set(coids))  # nothing resent
    assert coids.count(in_flight) == (0 if where == "after_record" else 1)
    new = exchange_record(log)[len(sent):]
    assert new, "trading carried on after the wait"
    [(recorded_at,)] = query(url, "SELECT extract(epoch FROM created_at)::float8 FROM orders WHERE client_order_id = %s", [in_flight])
    assert min(r["t"] for r in new) >= recorded_at + 0.5 - 0.1  # nothing sent while it might be on its way (0.1 s clock slack)


@pytest.mark.parametrize("rep", range(5))
def test_drill_two_trading_programs_started_at_the_same_moment(first_use, tmp_path, rep):
    """Two copies started together: exactly one trades; the other waits, saying so, and takes over
    only after the first has finished. Their orders never interleave."""
    url, log = first_use, tmp_path / "exchange.jsonl"
    env = dict(os.environ, DATABASE_URL=url)
    procs = [subprocess.Popen([*DRILL, "--exchange-log", str(log), "--rounds", "30", "--interval", "0.05",
                               "--name", name], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for name in ("A", "B")]
    outs = {name: p.communicate(timeout=60) for name, p in zip("AB", procs)}
    assert all(p.returncode == 0 for p in procs), outs

    def stamp(name, word):
        return float(next(line for line in outs[name][0].splitlines() if line.startswith(f"[{name}] {word} ")).split()[-1])

    first, second = sorted("AB", key=lambda n: stamp(n, "ready"))
    assert WAITING in outs[second][0] and WAITING not in outs[first][0]
    assert stamp(second, "ready") >= stamp(first, "done")
    sent = exchange_record(log)
    assert [r["by"] for r in sent] == [first] * 30 + [second] * 30  # one after the other, never mixed
    coids = [r["coid"] for r in sent]
    assert len(set(coids)) == 60
    # M13: the second program, on taking over, marks the first one's sent-but-unfilled orders 待查
    by = {r["coid"]: r["by"] for r in sent}
    status = dict(query(url, "SELECT client_order_id, status FROM orders"))
    assert set(status) == set(coids)
    assert {by[c] for c, s in status.items() if s == "UNKNOWN"} == {first}
    assert sorted(s for c, s in status.items()) == ["SENT"] * 30 + ["UNKNOWN"] * 30


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(url, seconds=60):
    end = time.monotonic() + seconds
    while True:
        try:
            psycopg.connect(url, connect_timeout=2).close()
            return
        except psycopg.OperationalError:
            if time.monotonic() > end:
                raise
            time.sleep(0.3)


@pytest.fixture
def own_server():
    """A database server of its own (normal durability), so stopping it does not disturb other tests."""
    name, port = f"tradebot-drill-{uuid.uuid4().hex[:8]}", free_port()
    subprocess.run(["docker", "run", "-d", "--name", name, "-e", "POSTGRES_PASSWORD=test",
                    "-p", f"127.0.0.1:{port}:5432", "postgres:17"], check=True, capture_output=True)
    url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
    try:
        wait_ready(url)
        yield name, url
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)


def test_drill_database_stopped_and_started_mid_run(own_server, tmp_path, monkeypatch):
    """The database goes away for a few seconds while the program trades. Nothing is sent while it is
    away, the program does not crash, and it carries on (lock retaken) once it is back."""
    name, url = own_server
    monkeypatch.setenv("DATABASE_URL", url)
    assert resume_cmd.main([]) == 0
    log = tmp_path / "exchange.jsonl"
    proc = subprocess.Popen([*DRILL, "--exchange-log", str(log), "--rounds", "300", "--interval", "0.05"],
                            env=dict(os.environ, DATABASE_URL=url), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    while len(exchange_record(log)) < 10:
        assert proc.poll() is None
        time.sleep(0.05)
    subprocess.run(["docker", "stop", "-t", "1", name], check=True, capture_output=True)
    down_from = time.time()
    time.sleep(3)
    down_to = time.time()
    subprocess.run(["docker", "start", name], check=True, capture_output=True)
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, err
    sent = exchange_record(log)
    assert not [r for r in sent if down_from + 0.5 < r["t"] < down_to]  # nothing sent while it was down
    assert any(r["t"] > down_to for r in sent)  # trading carried on afterwards
    rows = dict(query(url, "SELECT client_order_id, status FROM orders"))
    assert {r["coid"] for r in sent} <= set(rows)  # every order the exchange saw is recorded
    assert len({r["coid"] for r in sent}) == len(sent)
    assert set(rows.values()) <= {"SENT", "UNKNOWN"}  # anything caught mid-flight became 待查 on reconnect


def test_drill_database_container_removed_and_recreated_keeps_the_data(tmp_path):
    """`docker compose down` removes the database container; the data lives in the named volume and
    is all there after `docker compose up`. Uses the real docker-compose.yml under its own project name."""
    project, port = f"tradebot-drill-{uuid.uuid4().hex[:8]}", free_port()
    env = dict(os.environ, TRADEBOT_DB_PORT=str(port))
    compose = ["docker", "compose", "-f", str(ROOT / "docker-compose.yml"), "-p", project]
    url = f"postgresql://tradebot:tradebot-local@127.0.0.1:{port}/tradebot"
    try:
        subprocess.run([*compose, "up", "-d", "--wait"], env=env, check=True, capture_output=True, timeout=120)
        wait_ready(url)
        log = tmp_path / "exchange.jsonl"
        env_db = dict(os.environ, DATABASE_URL=url)
        assert subprocess.run([sys.executable, "-m", "tradebot.resume"], env=env_db, capture_output=True, cwd=ROOT).returncode == 0
        assert run_trader(url, log, "--rounds", "3").returncode == 0
        before = query(url, "SELECT client_order_id, status FROM orders ORDER BY 1")
        state = query(url, "SELECT day, baseline, stopped FROM risk_state")
        assert len(before) == 3 and state
        subprocess.run([*compose, "down"], env=env, check=True, capture_output=True, timeout=120)
        gone = subprocess.run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}", "-q"],
                              capture_output=True, text=True).stdout.strip()
        assert gone == ""  # the container really is gone
        subprocess.run([*compose, "up", "-d", "--wait"], env=env, check=True, capture_output=True, timeout=120)
        wait_ready(url)
        assert query(url, "SELECT client_order_id, status FROM orders ORDER BY 1") == before
        assert query(url, "SELECT day, baseline, stopped FROM risk_state") == state
        assert run_trader(url, log, "--rounds", "1").returncode == 0
        assert len(exchange_record(log)) == 4
    finally:
        subprocess.run([*compose, "down", "-v"], env=env, capture_output=True, timeout=120)


# ---- EP03 part 3-2: the ledger (rules/ledger.md B3, B13)

def ledger_consistent(url):
    """Positions equal ledger sums in both layers; the layers agree; every fill is whole."""
    strat = sorted(query(url, "SELECT book, asset, qty FROM strategy_positions WHERE qty <> 0"))
    sums = sorted(query(url, "SELECT book, asset, sum(qty) FROM ledger GROUP BY 1, 2 HAVING sum(qty) <> 0"))
    acct = sorted(query(url, "SELECT asset, qty FROM account_positions WHERE qty <> 0"))
    asums = sorted(query(url, "SELECT asset, sum(qty) FROM ledger GROUP BY 1 HAVING sum(qty) <> 0"))
    legs = query(url, "SELECT f.trade_id, count(l.id) FROM fills f LEFT JOIN ledger l "
                      "ON l.source = f.symbol || '#' || f.trade_id GROUP BY 1")
    orphans = query(url, "SELECT source FROM ledger WHERE kind = 'fill' AND source NOT IN "
                         "(SELECT symbol || '#' || trade_id FROM fills)")
    assert strat == sums and acct == asums, (strat, sums, acct, asums)
    assert all(n == 2 for _, n in legs), legs  # price 50,000, no fee: two legs each
    assert orphans == []


@pytest.mark.parametrize("rep", range(REPEATS))
def test_drill_killed_in_the_middle_of_writing_a_fill(first_use, tmp_path, rep):
    """SIGKILL after the first leg of fill N is written, before the rest. The database must hold either
    the whole fill or none of it; after a restart the books still add up and trading carries on."""
    url, log = first_use, tmp_path / "exchange.jsonl"
    n = random.Random(f"mid_fill{rep}").randint(1, 6)
    killed = run_trader(url, log, "--rounds", "10", "--fills", "--kill-at", f"mid_fill:{n}")
    assert killed.returncode == -9, killed.stderr + killed.stdout
    exchange_fills = [json.loads(x) for x in Path(f"{log}.fills").read_text(encoding="utf-8").splitlines()]
    recorded = [t for (t,) in query(url, "SELECT trade_id FROM fills ORDER BY at")]
    assert len(recorded) == n - 1  # fills 1..N-1 are in; fill N is not there at all
    assert recorded == [f["trade_id"] for f in exchange_fills[: n - 1]]
    assert query(url, "SELECT count(*) FROM ledger WHERE source = %s", [f"BTCUSDT#{exchange_fills[n - 1]['trade_id']}"]) == [(0,)]
    ledger_consistent(url)
    assert query(url, "SELECT qty FROM strategy_positions WHERE book = 'ma_cross' AND asset = 'BTC'") == \
        ([(Decimal("0.01") * (n - 1),)] if n > 1 else [])

    again = run_trader(url, log, "--rounds", "6", "--fills", "--takeover-wait", "0.3")
    assert again.returncode == 0, again.stderr + again.stdout
    ledger_consistent(url)
    after = [t for (t,) in query(url, "SELECT trade_id FROM fills")]
    assert len(after) > len(recorded), "fills are recorded again after the restart"
    lost = {f["trade_id"] for f in exchange_fills} - set(after)
    assert exchange_fills[n - 1]["trade_id"] in lost  # known limit (B3): not fetched again until EP07/EP08
