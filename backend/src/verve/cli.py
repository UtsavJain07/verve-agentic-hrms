"""The `verve` command line: serve the API, migrate, export the client schema, set up databases."""

import json
from pathlib import Path
from typing import Annotated, Final

import typer
import uvicorn
from pydantic import ValidationError
from pydantic_settings import BaseSettings

from verve.core.config import AdminSettings, OwnerSettings, Settings, read_secret
from verve.core.logging import configure_logging
from verve.main import client_openapi, create_app
from verve.ops.bootstrap import bootstrap
from verve.ops.migrations import head_revision, run_migrations
from verve.ops.preflight import run_preflight

DEFAULT_CLIENT_SCHEMA: Final = Path("frontend/src/lib/api/openapi.json")
# The database checked before the first deploy is the managed one, not the local admin database.
DEFAULT_PREFLIGHT_URL_ENV: Final = "NEON_PREFLIGHT_URL"

# Tracebacks never show local variables: they may hold URLs with passwords.
app = typer.Typer(
    name="verve",
    help="Verve API command line.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
db_app = typer.Typer(
    help="Set up a database with an admin connection.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(db_app, name="db")


@app.command()
def serve(
    # Inside a container the API must listen on every interface; compose publishes it on
    # 127.0.0.1 only.
    host: Annotated[str, typer.Option(help="Interface to listen on.")] = "0.0.0.0",  # noqa: S104
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8000,
    reload: Annotated[bool, typer.Option(help="Restart when the code changes (dev).")] = False,
) -> None:
    """Run the API with uvicorn (WEB_CONCURRENCY worker processes)."""
    settings = _load(Settings)
    configure_logging(settings.app_profile)
    uvicorn.run(
        "verve.main:create_app",
        factory=True,
        host=host,
        port=port,
        reload=reload,
        workers=settings.web_concurrency,
        server_header=False,
        access_log=False,
        log_config=None,
    )


@app.command()
def migrate() -> None:
    """Upgrade the database to the latest migration as the schema owner (DATABASE_URL_DIRECT)."""
    settings = _load(OwnerSettings)
    configure_logging(settings.app_profile)
    run_migrations(settings.database_url_direct.get_secret_value())
    typer.echo(f"The database is at the latest migration, {head_revision()}.")


@app.command()
def openapi(
    output: Annotated[
        Path, typer.Option(help="Where to write the schema.")
    ] = DEFAULT_CLIENT_SCHEMA,
) -> None:
    """Write the OpenAPI schema the web client is generated from."""
    # The schema does not depend on the environment, so the app is built from defaults.
    schema = client_openapi(create_app(Settings.model_construct()))
    output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    output.write_text(text, encoding="utf-8")
    typer.echo(f"Wrote {output}")


@db_app.command("bootstrap")
def db_bootstrap() -> None:
    """Create or update roles, extensions and grants (DATABASE_ADMIN_URL, VERVE_*_PASSWORD)."""
    settings = _load(AdminSettings)
    configure_logging(settings.app_profile)
    bootstrap(
        settings.database_admin_url.get_secret_value(),
        settings.verve_owner_password.get_secret_value(),
        settings.verve_app_password.get_secret_value(),
    )
    typer.echo("Roles, extensions and grants are in place.")


@db_app.command("preflight")
def db_preflight(
    url_env: Annotated[
        str, typer.Option(help="Variable that holds the admin URL of the database to check.")
    ] = DEFAULT_PREFLIGHT_URL_ENV,
) -> None:
    """Check that a server can host Verve, then rehearse bootstrap, migrations and readiness.

    The rehearsal sets random passwords on verve_owner and verve_app: run `verve db bootstrap`
    afterwards.
    """
    url = read_secret(url_env)
    if url is None:
        typer.echo(f"Set {url_env} to the admin URL of the database to check.", err=True)
        raise typer.Exit(code=2)
    report = run_preflight(url.get_secret_value())
    for check in report.checks:
        typer.echo(f"{'ok  ' if check.ok else 'FAIL'}  {check.name}: {check.detail}")
    if not report.ok:
        raise typer.Exit(code=1)


def _load[SettingsT: BaseSettings](settings_class: type[SettingsT]) -> SettingsT:
    """Read settings, or exit naming the variables that are missing or invalid."""
    try:
        return settings_class()
    except ValidationError as exc:
        for error in exc.errors():
            variable = "_".join(str(part) for part in error["loc"]).upper() or "settings"
            typer.echo(f"{variable}: {error['msg']}", err=True)
        raise typer.Exit(code=2) from exc
