"""Structural rules (rules/boundaries.md), checked by import-linter on every test run."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LINT = str(Path(sys.executable).parent / "lint-imports")


def lint(cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([LINT, "--no-cache"], cwd=cwd, capture_output=True, text=True)


def test_boundaries_hold():
    result = lint(ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "module, bad_line, contract",
    [
        ("strategy.py", "from .exchange import ExchangeClient\n", "strategy never reaches the exchange"),
        ("strategy.py", "from . import engine\n", "strategy never reaches the exchange"),
        ("risk.py", "from .exchange import ExchangeClient\n", "only the engine may use the exchange client"),
        ("resume.py", "from .exchange import ExchangeClient\n", "only the engine may use the exchange client"),
        ("order_log.py", "from .exchange import ExchangeClient\n", "only the engine may use the exchange client"),
        ("strategy.py", "from . import db\n", "strategy never touches the database"),
        ("strategy.py", "import psycopg\n", "strategy never touches the database"),
        ("strategy.py", "from .order_log import record_new\n", "strategy never touches the database"),
    ],
)
def test_boundary_check_catches_a_deliberate_violation(tmp_path, module, bad_line, contract):
    """Proof the guard works: a scratch copy with a forbidden import must fail, naming the rule."""
    shutil.copytree(ROOT / "tradebot", tmp_path / "tradebot")
    shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    target = tmp_path / "tradebot" / module
    target.write_text(bad_line + target.read_text(encoding="utf-8"), encoding="utf-8")
    result = lint(tmp_path)
    assert result.returncode != 0
    assert contract in result.stdout and "BROKEN" in result.stdout


def test_every_module_is_covered_by_the_exchange_contract():
    """A new module must be added to the contract, or it could reach the exchange unnoticed."""
    import tomllib

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    contract = next(c for c in config["tool"]["importlinter"]["contracts"] if c["name"] == "only the engine may use the exchange client")
    modules = {f"tradebot.{p.stem}" for p in (ROOT / "tradebot").glob("*.py")} - {"tradebot.__init__", "tradebot.engine", "tradebot.exchange"}
    assert modules <= set(contract["source_modules"]), modules - set(contract["source_modules"])
