"""Settings: profile rules, URL validation, and the shared `.env` file."""

import os
import re
import secrets
from datetime import date, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import BaseSettings

from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFault, AgentFaultKind, AgentFaults
from verve.core.config import (
    ACCESS_TOKEN_TTL,
    AGENT_FAULTS_REFUSED_MESSAGE,
    ANCHOR_REQUIRED_MESSAGE,
    DATABASE_REQUIRED_MESSAGE,
    DEFAULT_GUARD_FLAG_THRESHOLD,
    ENV_SETTINGS,
    FAKE_RECORDINGS_REFUSED_MESSAGE,
    FAULTS_REFUSED_MESSAGE,
    GUARD_THRESHOLD_PRECISION_MESSAGE,
    JWT_KEY_REQUIRED_MESSAGE,
    MIN_SECRET_LENGTH,
    REFRESH_GRACE,
    REFRESH_TOKEN_TTL,
    STATEMENT_TIMEOUT_MS,
    TRACING_VARIABLES,
    AdminSettings,
    AgentSettings,
    AppProfile,
    ClockSettings,
    CommonSettings,
    GuardSettings,
    LlmMode,
    LlmSettings,
    MaintenanceSettings,
    McpSettings,
    OwnerSettings,
    PayrollRulesSettings,
    RecordSource,
    Settings,
    TracingSettings,
    WorkerSettings,
    read_secret,
    url_scheme,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
ANCHOR = date(2026, 10, 26)
SETTINGS_CLASSES = (
    CommonSettings,
    ClockSettings,
    LlmSettings,
    AgentSettings,
    Settings,
    OwnerSettings,
    MaintenanceSettings,
    AdminSettings,
    PayrollRulesSettings,
    GuardSettings,
    McpSettings,
    TracingSettings,
)


def postgres_url(scheme: str = "postgresql") -> str:
    return f"{scheme}://verve_app:{secrets.token_hex(8)}@db.example.com:5432/verve"


def long_secret() -> str:
    return secrets.token_urlsafe(48)


def test_test_runs_never_see_a_local_env_file() -> None:
    assert all(cls.model_config.get("env_file") is None for cls in SETTINGS_CLASSES)
    assert Path.cwd() != REPO_ROOT
    assert not Path(".env").exists()
    assert not {
        "APP_PROFILE",
        "DATABASE_URL",
        "DATABASE_URL_DIRECT",
        "JWT_SECRET",
        "BFF_SHARED_SECRET",
        "VERVE_SEED_ANCHOR_DATE",
        "NEON_PREFLIGHT_URL",
    } & set(os.environ)


def test_processes_read_the_shared_env_file_and_tolerate_its_other_keys() -> None:
    assert ENV_SETTINGS.get("env_file") == ".env"
    assert ENV_SETTINGS.get("extra") == "ignore"
    assert ENV_SETTINGS.get("env_ignore_empty") is True


def test_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_profile is AppProfile.DEV
    assert settings.llm_mode is LlmMode.LIVE
    assert settings.app_anchor_date is None
    assert settings.app_commit == "unknown"
    assert settings.database_url is None
    assert settings.redis_url is None
    assert settings.web_concurrency == 1
    assert not settings.clock_frozen
    assert settings.frozen_clock_anchor is None
    assert settings.docs_enabled
    assert not settings.hsts_enabled
    assert settings.jwt_secret is None
    assert settings.bff_shared_secret is None
    assert settings.persona_login_enabled
    assert settings.access_token_ttl == ACCESS_TOKEN_TTL
    assert settings.refresh_token_ttl == REFRESH_TOKEN_TTL
    assert settings.refresh_grace == REFRESH_GRACE
    assert settings.statement_timeout_ms == STATEMENT_TIMEOUT_MS
    assert settings.payroll_rules_dir is None
    assert settings.groq_api_key is None
    assert settings.cloudflare_account_id is None
    assert settings.cloudflare_api_token is None
    assert settings.llm_cassette_dir == Path("evals/cassettes")
    assert settings.llm_cassette_suite == "e2e"
    assert settings.llm_record_source is RecordSource.LIVE
    assert settings.llm_faults is None
    assert settings.reranker_enabled
    assert settings.ai_daily_budget_user_tokens == 60_000
    assert settings.ai_daily_budget_global_tokens is None
    assert settings.agent_max_active_runs == 2
    assert settings.agent_active_seconds == 90
    assert settings.agent_faults == NO_AGENT_FAULTS
    assert not settings.agent_faults
    assert settings.langsmith_tracing is None
    assert settings.langchain_tracing_v2 is None
    assert settings.guard_flag_threshold == DEFAULT_GUARD_FLAG_THRESHOLD == 0.5
    assert settings.mcp_enabled
    assert settings.public_api_url == "http://localhost:8000"
    assert settings.public_web_url == "http://localhost:3000"
    assert settings.mcp_url == "http://localhost:8000/mcp"
    assert settings.mcp_allowed_hosts == ("localhost:8000", "127.0.0.1:8000")
    assert settings.mcp_allowed_origins == ()
    assert settings.trace_dir is None


@pytest.mark.parametrize("settings_class", SETTINGS_CLASSES)
def test_env_file_keys_for_compose_and_make_are_ignored(
    settings_class: type[BaseSettings], tmp_path: Path
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "COMPOSE_PROJECT_NAME=verve",
                f"POSTGRES_PASSWORD={secrets.token_urlsafe(16)}",
                "VERVE_API_PORT=8000",
                "VERVE_WEB_PORT=3000",
                "NEON_PREFLIGHT_URL=",
                "API_BASE_URL=http://localhost:8000",
                "APP_PROFILE=dev",
                f"DATABASE_URL_DIRECT={postgres_url()}",
                f"DATABASE_ADMIN_URL={postgres_url()}",
                f"VERVE_OWNER_PASSWORD={secrets.token_urlsafe(16)}",
                f"VERVE_APP_PASSWORD={secrets.token_urlsafe(16)}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = settings_class(_env_file=env_file)

    assert settings.model_dump().get("app_profile") is AppProfile.DEV


def test_env_file_values_are_read(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("APP_COMMIT=abc1234\nWEB_CONCURRENCY=3\n", encoding="utf-8")

    settings = Settings(_env_file=env_file)

    assert settings.app_commit == "abc1234"
    assert settings.web_concurrency == 3


@pytest.mark.parametrize("quote", ['"', "'"])
def test_quoted_env_file_values_are_unquoted(quote: str, tmp_path: Path) -> None:
    url = postgres_url()
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"APP_COMMIT={quote}abc1234{quote}\nDATABASE_URL={quote}{url}{quote}\n", encoding="utf-8"
    )

    settings = Settings(_env_file=env_file)

    assert settings.app_commit == "abc1234"
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url


def test_empty_values_in_the_env_file_fall_back_to_defaults(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    empty = ["APP_PROFILE", "LLM_MODE", "APP_ANCHOR_DATE", "APP_COMMIT"]
    empty += ["DATABASE_URL", "REDIS_URL", "WEB_CONCURRENCY"]
    env_file.write_text("".join(f"{name}=\n" for name in empty), encoding="utf-8")

    assert Settings(_env_file=env_file) == Settings(_env_file=None)


def test_empty_environment_variables_fall_back_to_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    defaults = Settings(_env_file=None)
    for name in ("APP_PROFILE", "LLM_MODE", "APP_ANCHOR_DATE", "DATABASE_URL", "WEB_CONCURRENCY"):
        monkeypatch.setenv(name, "")

    assert Settings(_env_file=None) == defaults


def test_environment_variables_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    url, jwt_secret, bff_secret = postgres_url(), long_secret(), long_secret()
    monkeypatch.setenv("APP_PROFILE", "demo")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("web_concurrency", "4")
    monkeypatch.setenv("JWT_SECRET", jwt_secret)
    monkeypatch.setenv("BFF_SHARED_SECRET", bff_secret)

    settings = Settings(_env_file=None)

    assert settings.app_profile is AppProfile.DEMO
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
    assert settings.web_concurrency == 4
    assert settings.jwt_secret is not None
    assert settings.jwt_secret.get_secret_value() == jwt_secret
    assert settings.bff_shared_secret is not None
    assert settings.bff_shared_secret.get_secret_value() == bff_secret


def test_test_profile_needs_an_anchor_date() -> None:
    with pytest.raises(ValidationError, match=re.escape(ANCHOR_REQUIRED_MESSAGE)):
        Settings(_env_file=None, app_profile=AppProfile.TEST)


def test_test_profile_freezes_the_clock_at_the_anchor_date() -> None:
    settings = Settings(_env_file=None, app_profile=AppProfile.TEST, app_anchor_date=ANCHOR)

    assert settings.clock_frozen
    assert settings.frozen_clock_anchor == ANCHOR
    assert settings.docs_enabled


@pytest.mark.parametrize("mode", [LlmMode.RECORD, LlmMode.REPLAY, LlmMode.REPLAY_OR_RECORD])
def test_recording_and_replay_freeze_the_clock(mode: LlmMode) -> None:
    with pytest.raises(ValidationError, match="APP_ANCHOR_DATE is required"):
        Settings(_env_file=None, llm_mode=mode)

    settings = Settings(_env_file=None, llm_mode=mode, app_anchor_date=ANCHOR)

    assert settings.clock_frozen
    assert settings.frozen_clock_anchor == ANCHOR


@pytest.mark.parametrize("mode", [LlmMode.LIVE, LlmMode.FAKE])
def test_live_and_fake_modes_use_real_time(mode: LlmMode) -> None:
    settings = Settings(_env_file=None, llm_mode=mode, app_anchor_date=ANCHOR)

    assert not settings.clock_frozen
    assert settings.frozen_clock_anchor is None


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_demo_and_prod_need_a_database_url(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(DATABASE_REQUIRED_MESSAGE)):
        Settings(_env_file=None, app_profile=profile, jwt_secret=long_secret())


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_demo_and_prod_need_a_signing_key(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(JWT_KEY_REQUIRED_MESSAGE)):
        Settings(_env_file=None, app_profile=profile, database_url=postgres_url())


def test_every_missing_deployment_setting_is_named_at_once() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None, app_profile=AppProfile.PROD)

    assert DATABASE_REQUIRED_MESSAGE in str(excinfo.value)
    assert JWT_KEY_REQUIRED_MESSAGE in str(excinfo.value)


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_demo_and_prod_serve_https_without_docs(profile: AppProfile) -> None:
    settings = Settings(
        _env_file=None, app_profile=profile, database_url=postgres_url(), jwt_secret=long_secret()
    )

    assert settings.hsts_enabled
    assert not settings.docs_enabled
    assert not settings.clock_frozen


@pytest.mark.parametrize(
    ("profile", "enabled"),
    [
        (AppProfile.DEV, True),
        (AppProfile.TEST, True),
        (AppProfile.DEMO, True),
        (AppProfile.PROD, False),
    ],
)
def test_persona_sign_in_is_off_in_prod(profile: AppProfile, enabled: bool) -> None:
    settings = Settings.model_construct(app_profile=profile)

    assert settings.persona_login_enabled is enabled


@pytest.mark.parametrize("field", ["jwt_secret", "bff_shared_secret"])
def test_signing_keys_must_be_long(field: str) -> None:
    short = "k" * (MIN_SECRET_LENGTH - 1)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None, **{field: short})

    assert f"must be at least {MIN_SECRET_LENGTH} characters long" in str(excinfo.value)
    assert short not in str(excinfo.value)
    assert Settings(_env_file=None, **{field: "k" * MIN_SECRET_LENGTH}) is not None


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+psycopg", "POSTGRESQL"])
def test_postgres_url_schemes_are_accepted(scheme: str) -> None:
    settings = Settings(_env_file=None, database_url=postgres_url(scheme))

    assert settings.database_url is not None


@pytest.mark.parametrize("url", ["mysql://verve:{}@db.example.com/verve", "verve:{}@db"])
def test_other_database_urls_are_rejected_without_echoing_them(url: str) -> None:
    password = secrets.token_hex(8)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None, database_url=url.format(password))

    assert "must be a PostgreSQL URL" in str(excinfo.value)
    assert password not in str(excinfo.value)


@pytest.mark.parametrize("url", ["redis://cache:6379/0", "rediss://cache:6380/0", "unix:///tmp/r"])
def test_redis_url_schemes_are_accepted(url: str) -> None:
    settings = Settings(_env_file=None, redis_url=url)

    assert settings.redis_url is not None
    assert settings.redis_url.get_secret_value() == url


def test_other_redis_urls_are_rejected() -> None:
    with pytest.raises(ValidationError, match="must be a Redis URL"):
        Settings(_env_file=None, redis_url="http://cache:6379")


def test_web_concurrency_must_be_positive() -> None:
    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        Settings(_env_file=None, web_concurrency=0)


def test_the_payroll_rules_folder_must_be_an_existing_folder(tmp_path: Path) -> None:
    rules_file = tmp_path / "FY2026-27.yaml"
    rules_file.write_text("fy: 2026-27\n")

    assert PayrollRulesSettings(_env_file=None, payroll_rules_dir=tmp_path).payroll_rules_dir == (
        tmp_path
    )
    for not_a_folder in (tmp_path / "missing", rules_file):
        with pytest.raises(ValidationError, match="payroll_rules_dir"):
            PayrollRulesSettings(_env_file=None, payroll_rules_dir=not_a_folder)


def test_the_api_and_the_worker_read_the_payroll_rules_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PAYROLL_RULES_DIR", str(tmp_path))

    assert Settings(_env_file=None).payroll_rules_dir == tmp_path
    worker = WorkerSettings(_env_file=None, database_url=postgres_url())
    assert worker.payroll_rules_dir == tmp_path


def deployed(profile: AppProfile, **values: object) -> Settings:
    return Settings(
        _env_file=None,
        app_profile=profile,
        database_url=postgres_url(),
        jwt_secret=long_secret(),
        **values,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_faults_and_fake_recordings_are_refused_outside_dev_and_test(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(FAULTS_REFUSED_MESSAGE)):
        deployed(profile, llm_faults="rerank:500")
    with pytest.raises(ValidationError, match=re.escape(FAKE_RECORDINGS_REFUSED_MESSAGE)):
        deployed(profile, llm_record_source=RecordSource.FAKE)
    with pytest.raises(ValidationError) as both:
        deployed(profile, llm_faults="embed:timeout", llm_record_source="fake")

    assert FAULTS_REFUSED_MESSAGE in str(both.value)
    assert FAKE_RECORDINGS_REFUSED_MESSAGE in str(both.value)


@pytest.mark.parametrize("settings_class", [WorkerSettings, MaintenanceSettings])
def test_the_worker_and_the_seed_refuse_faults_in_prod_too(
    settings_class: type[WorkerSettings | MaintenanceSettings],
) -> None:
    with pytest.raises(ValidationError, match=re.escape(FAULTS_REFUSED_MESSAGE)):
        settings_class(
            _env_file=None,
            app_profile=AppProfile.PROD,
            database_url=postgres_url(),
            database_url_direct=postgres_url(),
            llm_faults="chat.strong:429:5",
        )


@pytest.mark.parametrize("profile", [AppProfile.DEV, AppProfile.TEST])
def test_dev_and_test_may_inject_faults_and_record_from_the_fake(profile: AppProfile) -> None:
    settings = Settings(
        _env_file=None,
        app_profile=profile,
        app_anchor_date=ANCHOR,
        llm_faults="rerank:500;embed:timeout",
        llm_record_source="fake",
    )

    assert settings.llm_faults == "rerank:500;embed:timeout"
    assert settings.llm_record_source is RecordSource.FAKE


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_agent_faults_are_refused_outside_dev_and_test(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(AGENT_FAULTS_REFUSED_MESSAGE)):
        deployed(profile, agent_faults="crash_after_commit")

    assert not deployed(profile, agent_faults="").agent_faults


@pytest.mark.parametrize("profile", [AppProfile.DEV, AppProfile.TEST])
def test_dev_and_test_may_inject_agent_faults(
    monkeypatch: pytest.MonkeyPatch, profile: AppProfile
) -> None:
    monkeypatch.setenv("AGENT_FAULTS", "crash_after_commit:approve_leave; slow_node:route:2.5")

    settings = Settings(_env_file=None, app_profile=profile, app_anchor_date=ANCHOR)

    assert settings.agent_faults == AgentFaults(
        (
            AgentFault(AgentFaultKind.CRASH_AFTER_COMMIT, "approve_leave"),
            AgentFault(AgentFaultKind.SLOW_NODE, "route", 2.5),
        )
    )


def test_agent_faults_outside_the_grammar_are_refused() -> None:
    with pytest.raises(ValidationError, match="agent_faults") as excinfo:
        Settings(_env_file=None, agent_faults="crash_everywhere")

    assert "crash_everywhere" in str(excinfo.value)


def test_the_agent_limits_and_retention_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_MAX_ACTIVE_RUNS", "3")
    monkeypatch.setenv("AGENT_ACTIVE_SECONDS", "45")
    monkeypatch.setenv("AGENT_THREAD_RETENTION_DAYS", "30")

    settings = Settings(_env_file=None)
    worker = WorkerSettings(_env_file=None, database_url=postgres_url())

    assert (settings.agent_max_active_runs, settings.agent_active_seconds) == (3, 45)
    assert worker.agent_thread_retention_days == 30
    assert worker.agent_thread_retention == timedelta(days=30)
    assert WorkerSettings(
        _env_file=None, database_url=postgres_url(), agent_thread_retention_days=90
    ).agent_thread_retention == timedelta(days=90)


@pytest.mark.parametrize(
    "field", ["agent_max_active_runs", "agent_active_seconds", "agent_thread_retention_days"]
)
def test_agent_limits_must_be_positive(field: str) -> None:
    settings_class = WorkerSettings if field == "agent_thread_retention_days" else Settings
    with pytest.raises(ValidationError, match=field):
        settings_class(_env_file=None, database_url=postgres_url(), **{field: 0})


def test_the_api_and_the_worker_read_the_guard_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GUARD_FLAG_THRESHOLD", "0.75")

    assert Settings(_env_file=None).guard_flag_threshold == 0.75
    assert WorkerSettings(_env_file=None, database_url=postgres_url()).guard_flag_threshold == 0.75


@pytest.mark.parametrize("threshold", [0.01, 0.5, 0.99, 1])
def test_the_guard_threshold_is_above_zero_and_at_most_one(threshold: float) -> None:
    assert GuardSettings(_env_file=None, guard_flag_threshold=threshold).guard_flag_threshold == (
        threshold
    )


@pytest.mark.parametrize("threshold", [0, -0.5, 1.01, 2])
def test_a_guard_threshold_outside_its_range_is_refused(threshold: float) -> None:
    with pytest.raises(ValidationError, match="guard_flag_threshold"):
        GuardSettings(_env_file=None, guard_flag_threshold=threshold)


@pytest.mark.parametrize("threshold", ["0.505", "0.001", "0.999"])
def test_a_guard_threshold_has_two_decimals_at_most(
    monkeypatch: pytest.MonkeyPatch, threshold: str
) -> None:
    monkeypatch.setenv("GUARD_FLAG_THRESHOLD", threshold)

    with pytest.raises(ValidationError, match=re.escape(GUARD_THRESHOLD_PRECISION_MESSAGE)):
        Settings(_env_file=None)


@pytest.mark.parametrize("variable", TRACING_VARIABLES)
@pytest.mark.parametrize("value", ["true", "TRUE", "True", "1", "yes", "on", "anything-else"])
def test_tracing_switched_on_is_refused_without_echoing_its_value(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)

    message = str(excinfo.value)
    assert "Tracing must stay off" in message
    assert variable in message
    assert f"={value}" not in message
    assert "anything-else" not in message


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "no", "off", " false "])
def test_tracing_switched_off_is_allowed(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    for variable in TRACING_VARIABLES:
        monkeypatch.setenv(variable, value)

    assert Settings(_env_file=None).agent_max_active_runs == 2


def test_every_variable_that_switches_tracing_on_is_named_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")

    with pytest.raises(ValidationError, match="LANGSMITH_TRACING and LANGCHAIN_TRACING_V2"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "settings_class",
    [WorkerSettings, MaintenanceSettings, OwnerSettings, AdminSettings, PayrollRulesSettings],
)
def test_the_worker_and_the_command_line_refuse_tracing_too(
    monkeypatch: pytest.MonkeyPatch, settings_class: type[BaseSettings]
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")

    with pytest.raises(ValidationError, match="LANGSMITH_TRACING"):
        settings_class(
            _env_file=None,
            database_url=postgres_url(),
            database_url_direct=postgres_url(),
            database_admin_url=postgres_url(),
            verve_owner_password=long_secret(),
            verve_app_password=long_secret(),
        )


def test_tracing_switched_on_in_the_env_file_is_refused_too(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LANGCHAIN_TRACING_V2=true\n", encoding="utf-8")

    with pytest.raises(ValidationError, match="LANGCHAIN_TRACING_V2"):
        Settings(_env_file=env_file)


def test_the_demo_keeps_a_global_daily_budget_unless_one_is_set() -> None:
    assert deployed(AppProfile.DEMO).ai_daily_budget_global_tokens == 120_000
    assert (
        deployed(AppProfile.DEMO, ai_daily_budget_global_tokens=5000).ai_daily_budget_global_tokens
        == 5000
    )
    assert deployed(AppProfile.PROD).ai_daily_budget_global_tokens is None
    assert (
        Settings(_env_file=None, ai_daily_budget_global_tokens=9).ai_daily_budget_global_tokens == 9
    )


def test_an_empty_global_budget_in_the_env_file_falls_back_to_the_profiles(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "APP_PROFILE=demo",
                f"DATABASE_URL={postgres_url()}",
                f"JWT_SECRET={long_secret()}",
                "AI_DAILY_BUDGET_GLOBAL_TOKENS=",
                "AI_DAILY_BUDGET_USER_TOKENS=",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)

    assert settings.ai_daily_budget_global_tokens == 120_000
    assert settings.ai_daily_budget_user_tokens == 60_000


@pytest.mark.parametrize("field", ["ai_daily_budget_user_tokens", "ai_daily_budget_global_tokens"])
def test_daily_budgets_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError, match="greater than 0"):
        Settings(_env_file=None, **{field: 0})


@pytest.mark.parametrize("field", ["groq_api_key", "cloudflare_account_id", "cloudflare_api_token"])
@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_keys_count_as_unset(field: str, blank: str) -> None:
    assert getattr(Settings(_env_file=None, **{field: blank}), field) is None


def test_model_keys_are_secrets_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    key, token = secrets.token_hex(16), secrets.token_hex(20)
    monkeypatch.setenv("GROQ_API_KEY", key)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", token)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "")

    settings = Settings(_env_file=None)

    assert settings.groq_api_key is not None
    assert settings.groq_api_key.get_secret_value() == key
    assert settings.cloudflare_api_token is not None
    assert settings.cloudflare_api_token.get_secret_value() == token
    assert settings.cloudflare_account_id is None
    assert key not in repr(settings)
    assert token not in repr(settings)


@pytest.mark.parametrize("suite", ["rag-dev", "e2e", "corpus", "memory"])
def test_a_cassette_suite_is_a_folder_name(suite: str) -> None:
    assert Settings(_env_file=None, llm_cassette_suite=suite).llm_cassette_suite == suite


@pytest.mark.parametrize("suite", ["../corpus", "rag dev", "Rag-Dev", "", "rag-", "a" * 41])
def test_a_cassette_suite_that_is_no_folder_name_is_refused(suite: str) -> None:
    with pytest.raises(ValidationError, match="llm_cassette_suite"):
        Settings(_env_file=None, llm_cassette_suite=suite)


def test_the_reranker_can_be_turned_off_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RERANKER_ENABLED", "false")
    monkeypatch.setenv("LLM_CASSETTE_DIR", "/app/evals/cassettes")

    settings = Settings(_env_file=None)

    assert not settings.reranker_enabled
    assert settings.llm_cassette_dir == Path("/app/evals/cassettes")


def test_owner_and_admin_settings_require_their_urls() -> None:
    with pytest.raises(ValidationError, match="database_url_direct"):
        OwnerSettings(_env_file=None)
    with pytest.raises(ValidationError, match="database_url_direct"):
        MaintenanceSettings(_env_file=None)
    with pytest.raises(ValidationError, match="database_admin_url"):
        AdminSettings(_env_file=None)


def test_maintenance_settings_read_the_seed_anchor_and_the_clock() -> None:
    settings = MaintenanceSettings(
        _env_file=None,
        database_url_direct=postgres_url(),
        verve_seed_anchor_date=ANCHOR,
        app_profile=AppProfile.TEST,
        app_anchor_date=date(2026, 1, 2),
    )

    assert settings.verve_seed_anchor_date == ANCHOR
    assert settings.frozen_clock_anchor == date(2026, 1, 2)


@pytest.mark.parametrize(
    ("url", "scheme"),
    [
        ("postgresql://db/verve", "postgresql"),
        ("Redis://cache", "redis"),
        ("db.example.com:5432", None),
        ("", None),
    ],
)
def test_url_scheme(url: str, scheme: str | None) -> None:
    assert url_scheme(url) == scheme


def test_read_secret_prefers_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("PREFLIGHT_PROBE_URL=from-file\n", encoding="utf-8")
    monkeypatch.setenv("PREFLIGHT_PROBE_URL", "from-environment")

    secret = read_secret("PREFLIGHT_PROBE_URL")

    assert secret is not None
    assert secret.get_secret_value() == "from-environment"


def test_read_secret_falls_back_to_the_env_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("PREFLIGHT_PROBE_URL=from-file\n", encoding="utf-8")
    monkeypatch.setenv("PREFLIGHT_PROBE_URL", "")

    secret = read_secret("PREFLIGHT_PROBE_URL")

    assert secret is not None
    assert secret.get_secret_value() == "from-file"


@pytest.mark.parametrize("quote", ['"', "'"])
def test_read_secret_unquotes_env_file_values(
    quote: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = postgres_url()
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(f"PREFLIGHT_PROBE_URL={quote}{url}{quote}\n", encoding="utf-8")

    secret = read_secret("PREFLIGHT_PROBE_URL")

    assert secret is not None
    assert secret.get_secret_value() == url


def test_read_secret_treats_unset_and_empty_as_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("EMPTY_PROBE_URL=\n", encoding="utf-8")

    assert read_secret("EMPTY_PROBE_URL") is None
    assert read_secret("UNSET_PROBE_URL") is None


def test_the_public_api_urls_host_is_always_an_allowed_mcp_host() -> None:
    hosted = Settings(_env_file=None, public_api_url="https://Verve.example.com")
    local = Settings(_env_file=None, public_api_url="http://LOCALHOST:8000")

    assert hosted.mcp_allowed_hosts == ("localhost:8000", "127.0.0.1:8000", "verve.example.com")
    assert hosted.mcp_url == "https://Verve.example.com/mcp"
    assert local.mcp_allowed_hosts == ("localhost:8000", "127.0.0.1:8000")


def test_mcp_hosts_and_origins_are_comma_lists_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_ENABLED", "false")
    monkeypatch.setenv("PUBLIC_API_URL", "https://hr.example.com/verve")
    monkeypatch.setenv("PUBLIC_WEB_URL", "https://app.example.com")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", " API.example.com:8443 ,, [::1]:8000")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "https://Editor.example.com, http://127.0.0.1:5173")

    settings = Settings(_env_file=None)

    assert not settings.mcp_enabled
    assert settings.mcp_url == "https://hr.example.com/verve/mcp"
    assert settings.public_web_url == "https://app.example.com"
    assert settings.mcp_allowed_hosts == ("api.example.com:8443", "[::1]:8000", "hr.example.com")
    assert settings.mcp_allowed_origins == ("https://editor.example.com", "http://127.0.0.1:5173")


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/",
        "localhost:8000",
        "ftp://files.example.com",
        "https://user@verve.example.com",
        "https://verve.example.com?mode=demo",
        "https://verve.example.com#mcp",
        "https://",
    ],
)
@pytest.mark.parametrize("field", ["public_api_url", "public_web_url"])
def test_a_public_url_must_be_a_bare_http_address(field: str, url: str) -> None:
    with pytest.raises(ValidationError, match="without a trailing slash"):
        McpSettings(_env_file=None, **{field: url})


@pytest.mark.parametrize("hosts", ["http://localhost:8000", "local host", "localhost:8000/mcp"])
def test_an_allowed_host_is_a_host_and_an_optional_port(hosts: str) -> None:
    with pytest.raises(ValidationError, match="host or host:port"):
        McpSettings(_env_file=None, mcp_allowed_hosts=hosts)


@pytest.mark.parametrize(
    "origins", ["editor.example.com", "https://editor.example.com/", "ws://editor.example.com"]
)
def test_an_allowed_origin_is_a_scheme_a_host_and_an_optional_port(origins: str) -> None:
    with pytest.raises(ValidationError, match="must list origins"):
        McpSettings(_env_file=None, mcp_allowed_origins=origins)


def test_the_api_and_the_worker_read_the_trace_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TRACE_DIR", str(tmp_path))
    worker = WorkerSettings(_env_file=None, database_url=postgres_url(), app_profile=AppProfile.DEV)

    assert Settings(_env_file=None).trace_dir == tmp_path
    assert worker.trace_dir == tmp_path
    assert TracingSettings(_env_file=None).trace_dir == tmp_path
