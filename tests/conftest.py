import os
import subprocess
import time
import uuid

import psycopg
import pytest
from hypothesis import settings

# Fixed seed everywhere (see @seed in the tests). "thorough" is the budget used for the evidence report.
settings.register_profile("default", max_examples=300, deadline=None)
settings.register_profile("thorough", max_examples=5000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

PG_IMAGE = "postgres:17"


def _wait_ready(url: str, seconds: float = 60) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            psycopg.connect(url, connect_timeout=2).close()
            return
        except psycopg.OperationalError:
            if time.monotonic() > end:
                raise
            time.sleep(0.3)


@pytest.fixture(scope="session")
def pg_admin_url():
    """A throwaway PostgreSQL 17 server for this test run; never the real database.

    Set TEST_DATABASE_ADMIN_URL to reuse a running throwaway server (tools/break_it.py does).
    Without docker the database tests fail; they are never skipped.
    """
    given = os.environ.get("TEST_DATABASE_ADMIN_URL")
    if given:
        _wait_ready(given)
        yield given
        return
    name = f"tradebot-test-{uuid.uuid4().hex[:8]}"
    try:
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=test",
             "-p", "127.0.0.1::5432", PG_IMAGE, "-c", "fsync=off", "-c", "max_connections=300", "-c", "max_wal_size=256MB"],
            check=True, capture_output=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError) as e:
        pytest.fail(f"database tests need docker and the {PG_IMAGE} image: {e}")
    try:
        port = subprocess.run(["docker", "port", name, "5432/tcp"], check=True, capture_output=True,
                              text=True).stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        _wait_ready(url)
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)  # -v: also its data volume


def fresh_database(admin_url: str) -> str:
    name = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    return admin_url.rsplit("/", 1)[0] + "/" + name


def drop_database(admin_url: str, url: str) -> None:
    name = url.rsplit("/", 1)[1]
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def db_url(pg_admin_url, monkeypatch):
    """An empty database of its own for each test; DATABASE_URL points at it (for the commands too)."""
    url = fresh_database(pg_admin_url)
    monkeypatch.setenv("DATABASE_URL", url)
    yield url
    drop_database(pg_admin_url, url)
