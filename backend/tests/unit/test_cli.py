"""The `verve` command line, with servers and databases replaced by recorders."""

import ipaddress
import json
import secrets
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from verve import cli
from verve.ops.preflight import PreflightCheck, PreflightReport

CONTRACT_COMPONENTS = {
    "AppProfile",
    "CheckResult",
    "CheckStatus",
    "ClockInfo",
    "LiveResponse",
    "LlmMode",
    "MetaResponse",
    "MigrationCheckResult",
    "Problem",
    "ProblemFieldError",
    "ReadyChecks",
    "ReadyResponse",
    "ReadyStatus",
}


class Recorder:
    """Stands in for a function and remembers how it was called."""

    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self._result = result

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        return self._result


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def preflight_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test, rather than connect anywhere, if the command reaches the preflight."""

    def refuse(_url: str) -> PreflightReport:
        pytest.fail("the preflight must not run in this test")

    monkeypatch.setattr(cli, "run_preflight", refuse)


def postgres_url() -> str:
    return f"postgresql://verve:{secrets.token_hex(8)}@db.example.com:5432/verve"


def test_openapi_writes_the_client_schema(runner: CliRunner, tmp_path: Path) -> None:
    output = tmp_path / "openapi.json"

    result = runner.invoke(cli.app, ["openapi", "--output", str(output)])

    assert result.exit_code == 0, result.output
    assert f"Wrote {output}" in result.output
    text = output.read_text(encoding="utf-8")
    schema = json.loads(text)
    assert text == json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    assert schema["servers"] == [{"url": "/api/proxy"}]
    assert set(schema["paths"]) == {"/meta", "/health/live", "/health/ready"}
    assert set(schema["components"]["schemas"]) == CONTRACT_COMPONENTS
    operation_ids = {item["get"]["operationId"] for item in schema["paths"].values()}
    assert operation_ids == {"get_meta", "health_live", "health_ready"}


def test_openapi_output_is_stable(runner: CliRunner, tmp_path: Path) -> None:
    first, second = tmp_path / "first.json", tmp_path / "second.json"

    runner.invoke(cli.app, ["openapi", "--output", str(first)])
    runner.invoke(cli.app, ["openapi", "--output", str(second)])

    assert first.read_bytes() == second.read_bytes()


def test_openapi_defaults_to_the_web_clients_folder(
    runner: CliRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(cli.app, ["openapi"])

    assert result.exit_code == 0, result.output
    assert (tmp_path / "frontend" / "src" / "lib" / "api" / "openapi.json").is_file()


def test_serve_runs_the_app_factory_with_uvicorn(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Recorder()
    monkeypatch.setattr(cli.uvicorn, "run", run)

    result = runner.invoke(cli.app, ["serve"], env={"WEB_CONCURRENCY": "3"})

    assert result.exit_code == 0, result.output
    ((args, kwargs),) = run.calls
    assert args == ("verve.main:create_app",)
    assert ipaddress.ip_address(kwargs.pop("host")).is_unspecified
    assert kwargs == {
        "factory": True,
        "port": 8000,
        "reload": False,
        "workers": 3,
        "server_header": False,
        "access_log": False,
        "log_config": None,
    }


def test_serve_takes_host_port_and_reload(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Recorder()
    monkeypatch.setattr(cli.uvicorn, "run", run)

    result = runner.invoke(cli.app, ["serve", "--host", "127.0.0.1", "--port", "9000", "--reload"])

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = run.calls
    assert (kwargs["host"], kwargs["port"], kwargs["reload"]) == ("127.0.0.1", 9000, True)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"APP_PROFILE": "prod"}, "settings: Value error, DATABASE_URL is required"),
        ({"WEB_CONCURRENCY": "0"}, "WEB_CONCURRENCY: Input should be greater than or equal to 1"),
        ({"APP_PROFILE": "test"}, "APP_ANCHOR_DATE is required"),
    ],
)
def test_serve_refuses_invalid_settings(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], message: str
) -> None:
    run = Recorder()
    monkeypatch.setattr(cli.uvicorn, "run", run)

    result = runner.invoke(cli.app, ["serve"], env=env)

    assert result.exit_code == 2
    assert message in result.stderr
    assert not run.calls


def test_migrate_upgrades_the_owners_database(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_migrations = Recorder()
    monkeypatch.setattr(cli, "run_migrations", run_migrations)
    url = postgres_url()

    result = runner.invoke(cli.app, ["migrate"], env={"DATABASE_URL_DIRECT": url})

    assert result.exit_code == 0, result.output
    assert run_migrations.calls == [((url,), {})]
    assert "The database is at the latest migration, 0001." in result.stdout


def test_migrate_needs_the_owner_url(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["migrate"])

    assert result.exit_code == 2
    assert "DATABASE_URL_DIRECT: Field required" in result.stderr


def test_bootstrap_sets_up_roles_with_the_admin_url(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap = Recorder()
    monkeypatch.setattr(cli, "bootstrap", bootstrap)
    env = {
        "DATABASE_ADMIN_URL": postgres_url(),
        "VERVE_OWNER_PASSWORD": secrets.token_urlsafe(16),
        "VERVE_APP_PASSWORD": secrets.token_urlsafe(16),
    }

    result = runner.invoke(cli.app, ["db", "bootstrap"], env=env)

    assert result.exit_code == 0, result.output
    expected = (env["DATABASE_ADMIN_URL"], env["VERVE_OWNER_PASSWORD"], env["VERVE_APP_PASSWORD"])
    assert bootstrap.calls == [(expected, {})]
    assert "Roles, extensions and grants are in place." in result.stdout
    assert env["VERVE_APP_PASSWORD"] not in result.output


def test_bootstrap_names_every_missing_variable(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["db", "bootstrap"])

    assert result.exit_code == 2
    for name in ("DATABASE_ADMIN_URL", "VERVE_OWNER_PASSWORD", "VERVE_APP_PASSWORD"):
        assert f"{name}: Field required" in result.stderr


@pytest.mark.usefixtures("preflight_forbidden")
@pytest.mark.parametrize(
    ("args", "variable"),
    [
        ([], "NEON_PREFLIGHT_URL"),
        (["--url-env", "VERVE_TEST_PREFLIGHT_URL"], "VERVE_TEST_PREFLIGHT_URL"),
    ],
)
def test_preflight_needs_the_url_variable(
    runner: CliRunner, args: list[str], variable: str
) -> None:
    result = runner.invoke(cli.app, ["db", "preflight", *args])

    assert result.exit_code == 2
    assert f"Set {variable} to the admin URL of the database to check." in result.stderr


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
def test_preflight_prints_each_check(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, ok: bool, exit_code: int
) -> None:
    report = PreflightReport(
        (
            PreflightCheck("server version", ok=True, detail="PostgreSQL 18.1"),
            PreflightCheck("pgvector", ok=ok, detail="vector 0.8.1"),
        )
    )
    run_preflight = Recorder(report)
    monkeypatch.setattr(cli, "run_preflight", run_preflight)
    url = postgres_url()

    result = runner.invoke(
        cli.app,
        ["db", "preflight", "--url-env", "VERVE_TEST_PREFLIGHT_URL"],
        env={"VERVE_TEST_PREFLIGHT_URL": url},
    )

    assert result.exit_code == exit_code
    assert run_preflight.calls == [((url,), {})]
    lines = result.stdout.splitlines()
    assert lines[0] == "ok    server version: PostgreSQL 18.1"
    assert lines[1] == f"{'ok  ' if ok else 'FAIL'}  pgvector: vector 0.8.1"
    assert url not in result.output


def test_no_arguments_shows_help(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, [])

    assert "serve" in result.output
    assert "openapi" in result.output
