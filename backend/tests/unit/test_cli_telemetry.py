"""The commands of evaluation reports, load-test tokens and telemetry.

`verve evals load` loads a folder of reports on the direct database connection; `verve load
tokens` is refused outside dev and test, needs the API's signing key, and writes its JSON alone to
standard output or to a file only its owner reads; `verve telemetry status` says what is on and
never a value.
"""

import json
import secrets
import stat
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve import cli
from verve.core.config import MaintenanceSettings, Settings
from verve.ops.evals import LoadResult
from verve.ops.load_tokens import LoadTokensError, Minted


def postgres_url() -> str:
    return f"postgresql://verve_owner:{secrets.token_hex(8)}@db.example.com:5432/verve"


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_loading_reports_says_how_many_runs_were_loaded_and_unchanged(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[Any, Path, bool]] = []
    url = postgres_url()

    async def load(settings: MaintenanceSettings, folder: Path, *, if_changed: bool) -> LoadResult:
        calls.append((settings.database_url_direct.get_secret_value(), folder, if_changed))
        return LoadResult(loaded=2, skipped=1)

    monkeypatch.setattr(cli, "_load_reports", load)

    result = runner.invoke(
        cli.app,
        ["evals", "load", str(tmp_path), "--if-changed"],
        env={"DATABASE_URL_DIRECT": url},
    )

    assert result.exit_code == 0, result.output
    assert calls == [(url, tmp_path, True)]
    assert "Loaded 2 runs; 1 were unchanged." in plain(result.stdout)
    assert url not in plain(result.output)


def test_loading_reports_needs_an_existing_folder(runner: CliRunner, tmp_path: Path) -> None:
    missing = tmp_path / "missing"

    result = runner.invoke(
        cli.app, ["evals", "load", str(missing)], env={"DATABASE_URL_DIRECT": postgres_url()}
    )

    assert result.exit_code == 2


@pytest.mark.parametrize("profile", ["demo", "prod"])
def test_load_test_tokens_are_refused_outside_dev_and_test(runner: CliRunner, profile: str) -> None:
    env = {
        "APP_PROFILE": profile,
        "DATABASE_URL": postgres_url(),
        "JWT_SECRET": secrets.token_urlsafe(48),
    }

    result = runner.invoke(cli.app, ["load", "tokens", "--personas"], env=env)

    assert result.exit_code == 2
    assert "refused unless APP_PROFILE is dev or test" in plain(result.output)


def test_load_test_tokens_need_the_apis_signing_key(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["load", "tokens", "--employees", "3", "--pats", "1"])

    assert result.exit_code == 2
    assert "needs JWT_SECRET" in plain(result.stderr)


def minting_env() -> dict[str, str]:
    return {
        "APP_PROFILE": "dev",
        "DATABASE_URL": postgres_url(),
        "JWT_SECRET": secrets.token_urlsafe(48),
    }


def fake_load(monkeypatch: pytest.MonkeyPatch, minted: Minted | None, calls: list[Any]) -> None:
    async def load(
        _settings: Settings, url: str, secret: str, request: tuple[bool, int, int] | None
    ) -> tuple[int, Minted | None]:
        calls.append((url, secret, request))
        return 3, None if request is None else minted

    monkeypatch.setattr(cli, "_load_tokens", load)


def test_load_test_tokens_go_to_a_file_only_its_owner_reads(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env, calls = minting_env(), list[Any]()
    document: dict[str, Any] = {"version": 1, "expires_at": "2026-12-25T10:15:00+00:00"}
    document |= {"personas": {"priya": {}}}
    document |= {"employees": [{"token": secrets.token_hex(8)}] * 2, "pats": []}
    fake_load(monkeypatch, Minted(document=document, employees_found=2), calls)
    out = tmp_path / "tokens.json"

    result = runner.invoke(
        cli.app, ["load", "tokens", "--personas", "--employees", "4", "--out", str(out)], env=env
    )

    assert result.exit_code == 0, result.output
    assert calls == [(env["DATABASE_URL"], env["JWT_SECRET"], (True, 4, 10))]
    assert json.loads(out.read_text(encoding="utf-8")) == document
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert result.stdout == ""
    messages = plain(result.stderr)
    assert "Revoked 3 earlier load-test tokens." in messages
    assert "Only 2 people count in today's headcount" in messages
    assert "1 personas and 2 employees" in messages
    assert env["JWT_SECRET"] not in messages


def test_load_test_tokens_go_to_standard_output_as_json_alone(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = {"version": 1, "expires_at": None, "personas": {}, "employees": [], "pats": []}
    fake_load(monkeypatch, Minted(document=document, employees_found=150), [])

    result = runner.invoke(cli.app, ["load", "tokens", "--employees", "0"], env=minting_env())

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == document
    assert "Only" not in plain(result.stderr)


def test_revoking_load_test_tokens_mints_none(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[Any] = []
    fake_load(monkeypatch, None, calls)
    out = tmp_path / "tokens.json"

    result = runner.invoke(
        cli.app, ["load", "tokens", "--revoke", "--out", str(out)], env=minting_env()
    )

    assert result.exit_code == 0, result.output
    assert [request for *_, request in calls] == [None]
    assert not out.exists()
    assert result.stdout == ""
    assert "Revoked 3 earlier load-test tokens." in plain(result.stderr)


def test_too_few_token_holders_is_an_error(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def load(*_: Any) -> tuple[int, Minted | None]:
        raise LoadTokensError("10 personal access tokens need 5 managers; the database has 2.")

    monkeypatch.setattr(cli, "_load_tokens", load)

    result = runner.invoke(cli.app, ["load", "tokens"], env=minting_env())

    assert result.exit_code == 1
    assert "the database has 2" in plain(result.stderr)


def test_telemetry_is_off_by_default(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["telemetry", "status"])

    assert result.exit_code == 0, result.output
    assert plain(result.stdout).splitlines() == ["langfuse: off", "metrics: off"]


def test_telemetry_status_says_what_is_on_and_never_a_value(runner: CliRunner) -> None:
    public, private, scrape = (secrets.token_hex(12) for _ in range(3))
    env = {
        "LANGFUSE_PUBLIC_KEY": public,
        "LANGFUSE_SECRET_KEY": private,
        "LANGFUSE_BASE_URL": "https://cloud.langfuse.com",
        "LANGFUSE_PROJECT_ID": "verve-demo",
        "METRICS_ENABLED": "true",
        "METRICS_TOKEN": scrape,
    }

    result = runner.invoke(cli.app, ["telemetry", "status"], env=env)

    assert result.exit_code == 0, result.output
    assert plain(result.stdout).splitlines() == ["langfuse: on", "metrics: on"]
    assert not {public, private, scrape, "verve-demo", "cloud.langfuse.com"} & set(
        plain(result.output).split()
    )


def test_a_partial_langfuse_set_stops_the_status_naming_what_is_missing(
    runner: CliRunner,
) -> None:
    value = secrets.token_hex(12)

    result = runner.invoke(cli.app, ["telemetry", "status"], env={"LANGFUSE_SECRET_KEY": value})

    assert result.exit_code != 0
    assert "LANGFUSE_PUBLIC_KEY" in plain(result.output)
    assert value not in plain(result.output)
