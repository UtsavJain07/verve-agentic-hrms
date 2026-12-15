"""`verve copilot recover`: one recovery sweep of the assistant's runs, as the API runs it."""

import secrets
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from typer.testing import CliRunner

from testkit.cli import plain
from verve import cli
from verve.core.clock import SystemClock


def postgres_url() -> str:
    return f"postgresql://verve_app:{secrets.token_hex(8)}@db.example.com:5432/verve"


class Recovery:
    """Stands in for the recovery sweep: remembers its calls and recovers a fixed count."""

    def __init__(self, count: int) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self._count = count

    async def __call__(self, *args: Any) -> int:
        self.calls.append(args)
        return self._count


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.mark.parametrize(("count", "said"), [(3, "Recovered 3 runs."), (1, "Recovered 1 run.")])
def test_recover_runs_the_sweep_once_with_the_apis_connection_and_real_time(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, count: int, said: str
) -> None:
    recovery = Recovery(count)
    monkeypatch.setattr(cli, "recover_expired", recovery)
    url = postgres_url()

    result = runner.invoke(cli.app, ["copilot", "recover"], env={"DATABASE_URL": url})

    assert result.exit_code == 0, result.output
    ((sessions, lease_clock),) = recovery.calls
    assert isinstance(sessions, async_sessionmaker)
    assert isinstance(lease_clock, SystemClock)
    assert plain(result.stdout).strip() == said
    assert url not in plain(result.output)


def test_recover_needs_the_database_url(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["copilot", "recover"])

    assert result.exit_code == 2
    assert "DATABASE_URL:" in plain(result.stderr)


def test_recover_refuses_to_run_with_tracing_on(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery = Recovery(0)
    monkeypatch.setattr(cli, "recover_expired", recovery)

    result = runner.invoke(
        cli.app,
        ["copilot", "recover"],
        env={"DATABASE_URL": postgres_url(), "LANGSMITH_TRACING": "true"},
    )

    assert result.exit_code == 2
    assert "LANGSMITH_TRACING" in plain(result.stderr)
    assert recovery.calls == []


def test_the_help_lists_the_copilot_commands(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["copilot", "--help"])

    assert result.exit_code == 0
    assert "recover" in plain(result.output)
