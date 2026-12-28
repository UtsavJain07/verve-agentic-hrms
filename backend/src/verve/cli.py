"""The `verve` command line: the API, the worker, the database, the demo data and maintenance.

It serves the API, runs the worker, migrates and seeds the database, manages users, checks the
payroll rules, writes the client's schema, keeps the policy library's index, recovers the
assistant's abandoned runs, runs the memory probe, checks the analytics catalogue against the
views, loads the evaluation reports, mints load-test tokens (dev and test only) and says which
telemetry exports are on. Commands that change data (`seed`, `users set-password`, `knowledge
reindex`, `evals load`) connect with `DATABASE_URL_DIRECT` and run in an explicit `system`
context, and what they change is recorded in the audit log; `copilot recover` connects as
the API does, with `DATABASE_URL`. The seed and the reindex reach the AI models through a gateway
built from the same settings. Passwords are read from standard input, never from the command line,
where other users and the shell history would see them.
"""

import asyncio
import getpass
import json
import os
import stat
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Final

import psycopg
import typer
import uvicorn
from pydantic import ValidationError
from pydantic_settings import BaseSettings

from verve.ai.analytics.catalogue import SCHEMA as ANALYTICS_SCHEMA
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.copilot.runs import recover_expired
from verve.ai.llm import gateway_from_settings
from verve.core.clock import SystemClock, clock_from_settings
from verve.core.config import (
    LLM_DEV_PROFILES,
    AdminSettings,
    AppProfile,
    MaintenanceSettings,
    OwnerSettings,
    PayrollRulesSettings,
    Settings,
    TracingSettings,
    WorkerSettings,
    read_secret,
)
from verve.core.context import system_context
from verve.core.db import (
    CONNECT_TIMEOUT_SECONDS,
    libpq_url,
    make_engine,
    make_session_factory,
    transaction,
)
from verve.core.ids import ids_from_settings
from verve.core.logging import configure_logging
from verve.core.payroll_rules import rules_dir
from verve.jobs.worker import WorkerStartupError, run_worker
from verve.main import client_openapi, create_app
from verve.modules.identity.schemas import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from verve.modules.payroll.rules import check_rules_dir, load_rules_dir
from verve.ops.bootstrap import bootstrap
from verve.ops.evals import LoadResult, ReportRefused, load_reports
from verve.ops.knowledge import reindex_knowledge
from verve.ops.load_tokens import LoadTokensError, Minted, mint_load_tokens, revoke_load_tokens
from verve.ops.memory_probe import ProbeError, run_probe
from verve.ops.migrations import head_revision, run_migrations
from verve.ops.preflight import run_preflight
from verve.ops.users import set_user_password
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE, MAX_SIZE, MIN_SIZE
from verve.seed.store import (
    DatabaseNotEmptyError,
    SeedOutcome,
    SeedPart,
    SeedResult,
    seed_database,
)

DEFAULT_CLIENT_SCHEMA: Final = Path("frontend/src/lib/api/openapi.json")
# The database checked before the first deploy is the managed one, not the local admin database.
DEFAULT_PREFLIGHT_URL_ENV: Final = "NEON_PREFLIGHT_URL"
# Real people's records cannot be seeded back, so production never empties them.
RESET_REFUSED_IN_PROD: Final = (
    "--reset deletes every person, user, session and audit event, so it is refused when "
    "APP_PROFILE is prod."
)
# The tokens file's mode: its owner reads and writes it, nobody else.
OWNER_ONLY: Final = 0o600
LOAD_TOKENS_REFUSED: Final = (
    "verve load tokens mints sign-in tokens for load tests, so it is refused unless APP_PROFILE "
    "is dev or test."
)
LOAD_TOKENS_UNCONFIGURED: Final = (
    "verve load tokens needs JWT_SECRET, the key the API signs with, or the API refuses the "
    "tokens; it also needs DATABASE_URL."
)
DEFAULT_LOAD_EMPLOYEES: Final = 150
DEFAULT_LOAD_PATS: Final = 10

# The analytics views' columns, as the schema owner sees them.
ANALYTICS_COLUMNS_SQL: Final = (
    "SELECT table_name, column_name, data_type FROM information_schema.columns "
    "WHERE table_schema = %s ORDER BY table_name, ordinal_position"
)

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
users_app = typer.Typer(
    help="Manage users with a direct database connection.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(users_app, name="users")
payroll_app = typer.Typer(
    help="Check the payroll rules files.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(payroll_app, name="payroll")
knowledge_app = typer.Typer(
    help="Maintain the policy library's search index.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(knowledge_app, name="knowledge")
copilot_app = typer.Typer(
    help="Look after the assistant's runs with the API's database connection.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(copilot_app, name="copilot")
probe_app = typer.Typer(
    help="Measure the API in one process.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(probe_app, name="probe")
analytics_app = typer.Typer(
    help="Check Ask your data's catalogue against the database.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(analytics_app, name="analytics")
evals_app = typer.Typer(
    help="Load evaluation reports into the quality pages.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(evals_app, name="evals")
load_app = typer.Typer(
    help="Prepare load tests (dev and test only).",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(load_app, name="load")
telemetry_app = typer.Typer(
    help="Say which telemetry exports are on.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
app.add_typer(telemetry_app, name="telemetry")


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
def worker() -> None:
    """Run background jobs and the outbox relay until stopped (WORKER_CONCURRENCY at a time)."""
    settings = _load(WorkerSettings)
    configure_logging(settings.app_profile)
    try:
        asyncio.run(run_worker(settings))
    except WorkerStartupError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def migrate() -> None:
    """Upgrade the database to the latest migration as the schema owner (DATABASE_URL_DIRECT)."""
    settings = _load(OwnerSettings)
    configure_logging(settings.app_profile)
    run_migrations(settings.database_url_direct.get_secret_value())
    typer.echo(f"The database is at the latest migration, {head_revision()}.")


@app.command("seed")
def seed_command(
    seed: Annotated[
        int, typer.Option(help="Random seed; the same seed and anchor give the same data.")
    ] = DEFAULT_SEED,
    size: Annotated[
        int, typer.Option(min=MIN_SIZE, max=MAX_SIZE, help="How many people to create.")
    ] = DEFAULT_SIZE,
    anchor_date: Annotated[
        datetime | None,
        typer.Option(
            formats=["%Y-%m-%d"],
            help="The day the history leads up to. Default: VERVE_SEED_ANCHOR_DATE, else "
            "APP_ANCHOR_DATE when the clock is frozen, else today.",
        ),
    ] = None,
    if_empty: Annotated[
        bool,
        typer.Option(
            "--if-empty",
            help="Add only the parts of the demo data the database lacks (time and leave, "
            "payroll, talent, recruiting, onboarding, knowledge or the assistant's, for a "
            "company seeded by an older version); do nothing if it has them all.",
        ),
    ] = False,
    reset: Annotated[
        bool,
        typer.Option(
            "--reset",
            help="First delete all people, users, sessions and audit events (never in prod).",
        ),
    ] = False,
) -> None:
    """Create the synthetic demo company (DATABASE_URL_DIRECT, as the schema owner).

    The policy library's passages are embedded through the AI gateway the settings describe
    (LLM_MODE and the keys or recordings it needs).
    """
    if if_empty and reset:
        typer.echo("Pass either --if-empty or --reset, not both.", err=True)
        raise typer.Exit(code=2)
    settings = _load(MaintenanceSettings)
    configure_logging(settings.app_profile)
    if reset and settings.app_profile is AppProfile.PROD:
        typer.echo(RESET_REFUSED_IN_PROD, err=True)
        raise typer.Exit(code=2)
    anchor = anchor_date.date() if anchor_date is not None else seed_anchor(settings)
    try:
        result = asyncio.run(
            _seed(settings, seed=seed, size=size, anchor=anchor, if_empty=if_empty, reset=reset)
        )
    except DatabaseNotEmptyError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    if result.outcome is SeedOutcome.SKIPPED:
        typer.echo("The database already has data; nothing was seeded.")
    elif SeedPart.COMPANY in result.parts or not result.parts:
        typer.echo(f"Seeded {result.people} people (seed {seed}, anchor date {anchor}).")
    else:
        added = ", ".join(part.value for part in result.parts)
        typer.echo(f"Added {added} for {result.people} people (seed {seed}, anchor date {anchor}).")


async def _seed(  # noqa: PLR0913 - keyword-only, one per command-line option
    settings: MaintenanceSettings,
    *,
    seed: int,
    size: int,
    anchor: date,
    if_empty: bool,
    reset: bool,
) -> SeedResult:
    """Seed with a gateway built from the settings, and close it afterwards."""
    # The seed keeps its usage log in memory and its quotas in this process.
    gateway = gateway_from_settings(settings, sessions=None, redis=None)
    try:
        return await seed_database(
            settings.database_url_direct.get_secret_value(),
            seed=seed,
            size=size,
            anchor=anchor,
            if_empty=if_empty,
            reset=reset,
            gateway=gateway,
        )
    finally:
        await gateway.aclose()


def seed_anchor(settings: MaintenanceSettings) -> date:
    """Return the seed's anchor date when no `--anchor-date` is given."""
    if settings.verve_seed_anchor_date is not None:
        return settings.verve_seed_anchor_date
    # The frozen clock's today is its anchor; otherwise it is today in the company's time zone.
    return clock_from_settings(settings).today()


@users_app.command("set-password")
def users_set_password(
    email: Annotated[str, typer.Argument(help="The user's sign-in email.")],
) -> None:
    """Set a user's password, read from standard input, and end the user's sessions.

    Type it twice at the prompt, or pipe it in: `printf '%s' "$PW" | verve users set-password
    EMAIL`. It is never echoed and never read from the command line.
    """
    settings = _load(MaintenanceSettings)
    configure_logging(settings.app_profile)
    password = read_password()
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        typer.echo(
            f"The password must be {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters long.",
            err=True,
        )
        raise typer.Exit(code=2)
    clock = clock_from_settings(settings)
    found = asyncio.run(
        set_user_password(
            settings.database_url_direct.get_secret_value(),
            email,
            password,
            clock=clock,
            ids=ids_from_settings(settings, clock, "cli"),
        )
    )
    if not found:
        typer.echo(f"No user has the email {email}.", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Password set for {email}; their sessions were ended.")


def read_password() -> str:
    """Read a new password from standard input: prompted twice on a terminal, else one line."""
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("New password: ")
    if getpass.getpass("Repeat the password: ") != password:
        typer.echo("The passwords do not match.", err=True)
        raise typer.Exit(code=2)
    return password


@payroll_app.command("check-rules")
def payroll_check_rules(
    directory: Annotated[
        Path | None,
        typer.Option(
            "--dir",
            exists=True,
            file_okay=False,
            help="The folder to check. Default: PAYROLL_RULES_DIR, else the rules the backend "
            "ships with.",
        ),
    ] = None,
) -> None:
    """Check every payroll rules file (FY*.yaml) of a folder, as the API does at startup."""
    folder = (
        directory
        if directory is not None
        else rules_dir(_load(PayrollRulesSettings).payroll_rules_dir)
    )
    problems = check_rules_dir(folder)
    for problem in problems:
        typer.echo(problem)
    if problems:
        raise typer.Exit(code=1)
    book = load_rules_dir(folder)
    if not book.years:
        typer.echo(f"{folder} has no payroll rules files.")
    for fy in book.years:
        if (rules := book.get(fy)) is not None:
            typer.echo(f"FY {fy}: OK, rules version {rules.version}")


@knowledge_app.command("reindex")
def knowledge_reindex() -> None:
    """Clear passage vectors of other embedding models; the embedding job then makes them again.

    Run it after the embedding model changes (DATABASE_URL_DIRECT, as the schema owner).
    """
    settings = _load(MaintenanceSettings)
    configure_logging(settings.app_profile)
    model, cleared = asyncio.run(_reindex(settings))
    typer.echo(
        f"Cleared {cleared} passage vectors of other models; the embedding job makes them again "
        f"with {model}."
    )


async def _reindex(settings: MaintenanceSettings) -> tuple[str, int]:
    """Return the embedding model in use, and how many vectors of other models were cleared."""
    gateway = gateway_from_settings(settings, sessions=None, redis=None)
    try:
        model = gateway.embedding_model()
    finally:
        await gateway.aclose()
    clock = clock_from_settings(settings)
    cleared = await reindex_knowledge(
        settings.database_url_direct.get_secret_value(),
        model=model,
        clock=clock,
        ids=ids_from_settings(settings, clock, "cli"),
    )
    return model, cleared


@copilot_app.command("recover")
def copilot_recover() -> None:
    """Mark the assistant's runs whose lease expired as interrupted, so they can be resumed.

    The API does this at startup and every few seconds; this runs it once (DATABASE_URL).
    """
    settings = _load(Settings)
    configure_logging(settings.app_profile)
    if settings.database_url is None:
        typer.echo("DATABASE_URL: the database to recover runs in is not set.", err=True)
        raise typer.Exit(code=2)
    recovered = asyncio.run(_recover(settings, settings.database_url.get_secret_value()))
    typer.echo(f"Recovered {recovered} {'run' if recovered == 1 else 'runs'}.")


async def _recover(settings: Settings, url: str) -> int:
    """Run the recovery sweep once with the app role, against real time."""
    engine = make_engine(url)
    clock = clock_from_settings(settings)
    try:
        sessions = make_session_factory(
            engine, clock=clock, ids=ids_from_settings(settings, clock, "cli")
        )
        return await recover_expired(sessions, SystemClock())
    finally:
        await engine.dispose()


@probe_app.command("memory")
def probe_memory(
    document: Annotated[
        Path,
        typer.Option(exists=True, dir_okay=False, help="The policy to upload and ingest."),
    ],
    questions: Annotated[
        Path,
        typer.Option(exists=True, dir_okay=False, help="The questions to ask, as a JSON list."),
    ],
    record: Annotated[
        bool,
        typer.Option("--record", help="Record the model calls that have no recording yet."),
    ] = False,
    report: Annotated[
        Path | None, typer.Option(help="Also write the report to this file, as JSON.")
    ] = None,
) -> None:
    """Ingest a policy and answer questions in one process, then report its peak memory.

    It prints the report as JSON and fails when a question went unanswered or the process and
    its largest child held more than 450 MiB together, and without a report when a step (the
    upload, the ingestion, publishing or a question) failed.
    """
    settings = _load(Settings)
    configure_logging(settings.app_profile)
    try:
        result = asyncio.run(
            run_probe(settings, document=document, questions=questions, record=record)
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    except ProbeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    text = json.dumps(result.as_dict(), indent=2, sort_keys=True)
    typer.echo(text)
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(text + "\n", encoding="utf-8")
    if not result.ok:
        raise typer.Exit(code=1)


@analytics_app.command("check")
def analytics_check() -> None:
    """Compare the analytics catalogue with the database's views (DATABASE_URL_DIRECT)."""
    settings = _load(OwnerSettings)
    configure_logging(settings.app_profile)
    live = analytics_columns(settings.database_url_direct.get_secret_value())
    catalogue = Catalogue.load()
    if not live and not catalogue.views:
        typer.echo("The analytics views do not exist yet, and the catalogue lists none.")
        return
    problems = catalogue.differences(live)
    for problem in problems:
        typer.echo(f"FAIL  {problem}")
    if problems:
        raise typer.Exit(code=1)
    for view in catalogue.views:
        typer.echo(f"ok    {view.name}: {len(view.columns)} columns")


def analytics_columns(url: str) -> dict[str, dict[str, str]]:
    """Return each view of the analytics schema with its columns' Postgres types, in order."""
    views: dict[str, dict[str, str]] = {}
    with psycopg.connect(libpq_url(url), connect_timeout=CONNECT_TIMEOUT_SECONDS) as connection:
        for view, column, data_type in connection.execute(
            ANALYTICS_COLUMNS_SQL, (ANALYTICS_SCHEMA,)
        ):
            views.setdefault(view, {})[column] = data_type
    return views


@evals_app.command("load")
def evals_load(
    folder: Annotated[
        Path,
        typer.Argument(
            exists=True, file_okay=False, help="A folder of run folders, each with a report."
        ),
    ],
    if_changed: Annotated[
        bool,
        typer.Option("--if-changed", help="Skip the runs whose report is already loaded."),
    ] = False,
) -> None:
    """Load the evaluation reports under a folder into the quality pages (DATABASE_URL_DIRECT).

    Each run is checked against the report schema and written with its results in one
    transaction; a folder that fails the check is refused, and nothing of the load is written:
    the command names the path and the reason on stderr and exits 1.
    """
    settings = _load(MaintenanceSettings)
    configure_logging(settings.app_profile)
    try:
        result = asyncio.run(_load_reports(settings, folder, if_changed=if_changed))
    except ReportRefused as refused:
        typer.echo(f"Refused {refused.path}: {refused.reason}", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(f"Loaded {result.loaded} runs; {result.skipped} were unchanged.")


async def _load_reports(
    settings: MaintenanceSettings, folder: Path, *, if_changed: bool
) -> LoadResult:
    """Load the reports in one `system` transaction, on an engine of its own."""
    engine = make_engine(settings.database_url_direct.get_secret_value())
    clock = clock_from_settings(settings)
    try:
        sessions = make_session_factory(
            engine, clock=clock, ids=ids_from_settings(settings, clock, "cli")
        )
        async with transaction(sessions, system_context("evals_load")) as session:
            return await load_reports(folder, session, if_changed=if_changed)
    finally:
        await engine.dispose()


@load_app.command("tokens")
def load_tokens(
    personas: Annotated[
        bool, typer.Option("--personas", help="Mint a token for each demo persona.")
    ] = False,
    employees: Annotated[
        int, typer.Option(min=0, help="Mint a token for this many seeded employees.")
    ] = DEFAULT_LOAD_EMPLOYEES,
    pats: Annotated[
        int, typer.Option(min=0, help="Create this many personal access tokens for MCP.")
    ] = DEFAULT_LOAD_PATS,
    out: Annotated[Path | None, typer.Option(help="Where to write the tokens, as JSON.")] = None,
    revoke: Annotated[
        bool, typer.Option("--revoke", help="Revoke the load-test tokens instead.")
    ] = False,
) -> None:
    """Mint short-lived sign-in tokens and personal access tokens for a load test (dev and test).

    Earlier `load-<n>` tokens are revoked first; `--revoke` only revokes them. The names
    `load-<n>` are this command's: any active personal access token so named, whoever made it,
    is revoked. The tokens go to `--out` (a file left readable by its owner only, even one that
    existed) or standard output, as JSON; messages go to standard error, so `--out /dev/stdout`
    gives the JSON alone.
    """
    settings = _load(Settings)
    configure_logging(settings.app_profile, stream=sys.stderr)
    if settings.app_profile not in LLM_DEV_PROFILES:
        typer.echo(LOAD_TOKENS_REFUSED, err=True)
        raise typer.Exit(code=2)
    if settings.jwt_secret is None or settings.database_url is None:
        typer.echo(LOAD_TOKENS_UNCONFIGURED, err=True)
        raise typer.Exit(code=2)
    request = None if revoke else (personas, employees, pats)
    url, secret = settings.database_url.get_secret_value(), settings.jwt_secret.get_secret_value()
    try:
        revoked, minted = asyncio.run(_load_tokens(settings, url, secret, request))
    except LoadTokensError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Revoked {revoked} earlier load-test tokens.", err=True)
    if minted is None:
        return
    document = minted.document
    if minted.employees_found < employees:
        typer.echo(
            f"Only {minted.employees_found} people count in today's headcount and can sign in; "
            "each of them has a token.",
            err=True,
        )
    typer.echo(
        f"Minted sign-in tokens for {len(document['personas'])} personas and "
        f"{len(document['employees'])} employees (valid until {document['expires_at']}), and "
        f"{len(document['pats'])} personal access tokens named load-<n>.",
        err=True,
    )
    _write_private(out, json.dumps(document, indent=2) + "\n")


async def _load_tokens(
    settings: Settings, url: str, secret: str, request: tuple[bool, int, int] | None
) -> tuple[int, Minted | None]:
    """Revoke earlier load-test tokens, then mint new ones unless `request` is `None`."""
    engine = make_engine(url)
    clock = clock_from_settings(settings)
    ids = ids_from_settings(settings, clock, "cli")
    try:
        sessions = make_session_factory(engine, clock=clock, ids=ids)
        revoked = await revoke_load_tokens(sessions)
        if request is None:
            return revoked, None
        personas, employees, pats = request
        minted = await mint_load_tokens(
            sessions,
            clock=clock,
            ids=ids,
            secret=secret,
            ttl=settings.access_token_ttl,
            personas=personas,
            employees=employees,
            pats=pats,
        )
        return revoked, minted
    finally:
        await engine.dispose()


def _write_private(out: Path | None, text: str) -> None:
    """Write `text` to standard output, or to `out` readable by its owner only."""
    if out is None or str(out) == "-":
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, OWNER_ONLY)
    if stat.S_ISREG(os.fstat(descriptor).st_mode):
        # A file that existed keeps its mode through `os.open`: narrow it before writing.
        os.fchmod(descriptor, OWNER_ONLY)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)


@telemetry_app.command("status")
def telemetry_status() -> None:
    """Say whether spans go to Langfuse and whether metrics are served; never a value."""
    settings = _load(TracingSettings)
    configure_logging(settings.app_profile)
    typer.echo(f"langfuse: {_on_off(settings.langfuse_enabled)}")
    typer.echo(f"metrics: {_on_off(settings.metrics_enabled)}")


def _on_off(enabled: bool) -> str:
    return "on" if enabled else "off"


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
