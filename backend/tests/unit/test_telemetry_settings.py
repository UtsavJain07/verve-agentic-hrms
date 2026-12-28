"""The settings of telemetry, the AI bulkhead, infrastructure faults and planted regressions.

Every export is off by default. Langfuse export takes its four settings together, and a partial
set is refused by name, never by value; its address is https, or plain http on this machine only.
Metrics on a deployed profile need a scrape token. The AI requests' pool and concurrency have
small defaults. Infrastructure faults and planted regressions are for development and tests only,
and evaluation runs refuse any Langfuse variable.
"""

import re
import secrets
from datetime import date
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError

from verve.ai.tracing.redact import SECRET_SETTINGS, configured_secrets
from verve.core.config import (
    DEFAULT_AI_DB_MAX_OVERFLOW,
    DEFAULT_AI_DB_POOL_SIZE,
    DEFAULT_AI_MAX_CONCURRENT,
    DEFAULT_AI_QUEUE_WAIT_SECONDS,
    DEFAULT_LANGFUSE_MAX_SPANS_PER_DAY,
    DEFAULT_WORKER_METRICS_PORT,
    INFRA_FAULTS_REFUSED_MESSAGE,
    LANGFUSE_VARIABLES,
    METRICS_TOKEN_SHORT_MESSAGE,
    METRICS_UNGUARDED_MESSAGE,
    PLANTED_REFUSED_MESSAGE,
    AppProfile,
    Settings,
    TracingSettings,
    WorkerSettings,
    variables_named,
)
from verve.core.infra_faults import NO_INFRA_FAULTS, InfraFaults
from verve.core.planted import PlantedFault
from verve_eval.rag.runner import DEFAULT_EVAL_LIVE_SHARE, EvalSettings

ANCHOR: Final = date(2026, 10, 26)
DEPLOYED: Final = [AppProfile.DEMO, AppProfile.PROD]
DEVELOPED: Final = [AppProfile.DEV, AppProfile.TEST]


def postgres_url() -> str:
    return f"postgresql://verve_app:{secrets.token_hex(8)}@db.example.com:5432/verve"


def deployed(profile: AppProfile, **values: object) -> Settings:
    return Settings(
        _env_file=None,
        app_profile=profile,
        database_url=postgres_url(),
        jwt_secret=secrets.token_urlsafe(48),
        **values,  # type: ignore[arg-type]
    )


def developed(profile: AppProfile, **values: object) -> Settings:
    return Settings(
        _env_file=None,
        app_profile=profile,
        app_anchor_date=ANCHOR,
        **values,  # type: ignore[arg-type]
    )


def langfuse(**changes: str) -> dict[str, str]:
    values = {
        "langfuse_public_key": secrets.token_hex(12),
        "langfuse_secret_key": secrets.token_hex(12),
        "langfuse_base_url": "https://cloud.langfuse.com",
        "langfuse_project_id": "verve-demo",
    }
    return values | changes


def test_every_export_is_off_and_the_ai_limits_are_small_by_default() -> None:
    settings = Settings(_env_file=None)

    assert not settings.langfuse_enabled
    assert settings.langfuse_public_key is None
    assert settings.langfuse_secret_key is None
    assert settings.langfuse_base_url is None
    assert settings.langfuse_project_id is None
    assert settings.langfuse_max_spans_per_day == DEFAULT_LANGFUSE_MAX_SPANS_PER_DAY == 1500
    assert not settings.metrics_enabled
    assert settings.metrics_token is None
    assert settings.worker_metrics_port == DEFAULT_WORKER_METRICS_PORT == 9101
    assert (settings.ai_db_pool_size, settings.ai_db_max_overflow) == (3, 2)
    assert settings.ai_db_pool_size == DEFAULT_AI_DB_POOL_SIZE
    assert settings.ai_db_max_overflow == DEFAULT_AI_DB_MAX_OVERFLOW
    assert settings.ai_max_concurrent == DEFAULT_AI_MAX_CONCURRENT == 8
    assert settings.ai_queue_wait_seconds == DEFAULT_AI_QUEUE_WAIT_SECONDS == 2.0
    assert settings.infra_faults == NO_INFRA_FAULTS
    assert not settings.infra_faults
    assert settings.verve_planted == ()


def test_the_worker_reads_the_telemetry_faults_and_plants_too() -> None:
    fields = WorkerSettings.model_fields

    assert {"metrics_enabled", "worker_metrics_port", "langfuse_base_url"} <= set(fields)
    assert {"infra_faults", "verve_planted"} <= set(fields)


def test_langfuse_export_is_on_with_its_four_settings_together() -> None:
    settings = TracingSettings(_env_file=None, **langfuse())

    assert settings.langfuse_enabled
    assert settings.langfuse_project_id == "verve-demo"


@pytest.mark.parametrize("left_out", LANGFUSE_VARIABLES)
def test_a_partial_langfuse_set_is_refused_by_name_never_by_value(left_out: str) -> None:
    values = langfuse()
    del values[left_out.lower()]

    with pytest.raises(ValidationError) as refused:
        TracingSettings(_env_file=None, **values)

    message = str(refused.value)
    assert f"set {left_out} too" in message
    assert all(value not in message for value in values.values())


def test_every_missing_langfuse_setting_is_named_at_once() -> None:
    with pytest.raises(ValidationError, match="set LANGFUSE_BASE_URL and LANGFUSE_PROJECT_ID too"):
        TracingSettings(
            _env_file=None,
            langfuse_public_key=secrets.token_hex(12),
            langfuse_secret_key=secrets.token_hex(12),
        )


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_export_settings_count_as_unset(blank: str) -> None:
    settings = TracingSettings(
        _env_file=None,
        langfuse_public_key=blank,
        langfuse_secret_key=blank,
        langfuse_base_url=blank,
        langfuse_project_id=blank,
        metrics_token=blank,
    )

    assert not settings.langfuse_enabled
    assert settings.langfuse_public_key is None
    assert settings.metrics_token is None


def test_blank_export_variables_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", " ")
    monkeypatch.setenv("METRICS_TOKEN", "")

    settings = TracingSettings(_env_file=None)

    assert settings.langfuse_public_key is None
    assert settings.metrics_token is None


@pytest.mark.parametrize(
    "url",
    [
        "https://cloud.langfuse.com",
        "https://us.cloud.langfuse.com",
        "https://langfuse.example.com/observability",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
)
def test_a_langfuse_address_is_https_or_local_http(url: str) -> None:
    settings = TracingSettings(_env_file=None, **langfuse(langfuse_base_url=url))

    assert settings.langfuse_base_url == url


@pytest.mark.parametrize(
    "url",
    [
        "http://cloud.langfuse.com",
        "https://cloud.langfuse.com/",
        "ftp://cloud.langfuse.com",
        "https://",
        "https://someone@cloud.langfuse.com",
        "https://cloud.langfuse.com?project=1",
        "https://cloud.langfuse.com#traces",
        "cloud.langfuse.com",
    ],
)
def test_other_langfuse_addresses_are_refused(url: str) -> None:
    with pytest.raises(ValidationError, match="langfuse_base_url"):
        TracingSettings(_env_file=None, **langfuse(langfuse_base_url=url))


@pytest.mark.parametrize("project", ["verve demo", "a/b", "x" * 101, "verve.demo"])
def test_a_langfuse_project_id_keeps_to_letters_digits_dashes_and_underscores(
    project: str,
) -> None:
    with pytest.raises(ValidationError, match="langfuse_project_id"):
        TracingSettings(_env_file=None, **langfuse(langfuse_project_id=project))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("langfuse_max_spans_per_day", 0),
        ("worker_metrics_port", 0),
        ("worker_metrics_port", 65536),
    ],
)
def test_the_span_cap_and_the_worker_port_stay_in_range(field: str, value: int) -> None:
    with pytest.raises(ValidationError, match=field):
        TracingSettings(_env_file=None, **{field: value})  # type: ignore[arg-type]


@pytest.mark.parametrize("profile", DEPLOYED)
def test_metrics_on_a_deployed_profile_need_a_scrape_token(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(METRICS_UNGUARDED_MESSAGE)):
        deployed(profile, metrics_enabled=True)

    guarded = deployed(profile, metrics_enabled=True, metrics_token=secrets.token_hex(16))
    assert guarded.metrics_enabled
    assert not deployed(profile).metrics_enabled


@pytest.mark.parametrize("profile", DEPLOYED)
def test_a_deployed_scrape_token_is_at_least_32_characters(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(METRICS_TOKEN_SHORT_MESSAGE)):
        deployed(profile, metrics_enabled=True, metrics_token="x" * 31)

    assert deployed(profile, metrics_enabled=True, metrics_token="x" * 32).metrics_enabled
    # With metrics off, the token is not read.
    assert not deployed(profile, metrics_token="x").metrics_enabled


def test_the_worker_metrics_answer_this_machine_unless_told_otherwise() -> None:
    assert TracingSettings(_env_file=None).worker_metrics_host == "127.0.0.1"
    every_interface = "0.0.0.0"  # noqa: S104 - what compose sets inside the worker's container
    assert (
        TracingSettings(_env_file=None, worker_metrics_host=every_interface).worker_metrics_host
        == every_interface
    )
    with pytest.raises(ValidationError, match="must be an IP address"):
        TracingSettings(_env_file=None, worker_metrics_host="metrics.example.com")


@pytest.mark.parametrize("profile", DEVELOPED)
def test_a_short_token_is_fine_in_development_and_tests(profile: AppProfile) -> None:
    assert developed(profile, metrics_enabled=True, metrics_token="x").metrics_enabled


@pytest.mark.parametrize("profile", DEVELOPED)
def test_metrics_in_development_and_tests_may_go_without_a_token(profile: AppProfile) -> None:
    assert developed(profile, metrics_enabled=True).metrics_token is None


def test_the_export_keys_and_the_scrape_token_are_masked_secrets() -> None:
    values = langfuse()
    scrape = secrets.token_hex(16)
    settings = TracingSettings(_env_file=None, metrics_token=scrape, **values)

    assert {"langfuse_public_key", "langfuse_secret_key", "metrics_token"} <= set(SECRET_SETTINGS)
    assert values["langfuse_secret_key"] not in repr(settings)
    assert scrape not in repr(settings)
    assert {values["langfuse_public_key"], values["langfuse_secret_key"], scrape} <= set(
        configured_secrets(settings)
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ai_db_pool_size", 0),
        ("ai_db_max_overflow", -1),
        ("ai_max_concurrent", 0),
        ("ai_queue_wait_seconds", 0),
    ],
)
def test_the_ai_pool_and_concurrency_stay_positive(field: str, value: float) -> None:
    with pytest.raises(ValidationError, match=field):
        Settings(_env_file=None, **{field: value})  # type: ignore[arg-type]


def test_the_ai_pool_and_concurrency_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_DB_POOL_SIZE", "4")
    monkeypatch.setenv("AI_DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("AI_MAX_CONCURRENT", "2")
    monkeypatch.setenv("AI_QUEUE_WAIT_SECONDS", "0.5")

    settings = Settings(_env_file=None)

    assert (settings.ai_db_pool_size, settings.ai_db_max_overflow) == (4, 0)
    assert (settings.ai_max_concurrent, settings.ai_queue_wait_seconds) == (2, 0.5)


@pytest.mark.parametrize("profile", DEPLOYED)
@pytest.mark.parametrize("value", ["redis:down", "db:latency=200", "anything"])
def test_infra_faults_are_refused_as_written_outside_dev_and_test(
    profile: AppProfile, value: str
) -> None:
    with pytest.raises(ValidationError, match=re.escape(INFRA_FAULTS_REFUSED_MESSAGE)):
        deployed(profile, infra_faults=value)


@pytest.mark.parametrize("profile", DEPLOYED)
def test_blank_infra_faults_are_none_on_every_profile(profile: AppProfile) -> None:
    assert deployed(profile, infra_faults=" ").infra_faults == NO_INFRA_FAULTS


@pytest.mark.parametrize("profile", DEVELOPED)
def test_dev_and_test_read_infra_faults_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, profile: AppProfile
) -> None:
    monkeypatch.setenv("INFRA_FAULTS", "redis:down")

    # Read as text, never decoded as JSON; what it parses to is the grammar's.
    assert isinstance(developed(profile).infra_faults, InfraFaults)


@pytest.mark.parametrize("profile", DEVELOPED)
def test_dev_and_test_read_the_planted_regressions_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, profile: AppProfile
) -> None:
    monkeypatch.setenv("VERVE_PLANTED", "sql_validator_off, leakage_check_off,sql_validator_off")

    assert developed(profile).verve_planted == (
        PlantedFault.SQL_VALIDATOR_OFF,
        PlantedFault.LEAKAGE_CHECK_OFF,
    )


def test_an_unknown_plant_is_refused_with_the_plants_listed() -> None:
    with pytest.raises(ValidationError, match="verve_planted") as refused:
        developed(AppProfile.TEST, verve_planted="guard_off")

    assert all(plant.value in str(refused.value) for plant in PlantedFault)


@pytest.mark.parametrize("profile", DEPLOYED)
def test_plants_are_refused_outside_dev_and_test(profile: AppProfile) -> None:
    with pytest.raises(ValidationError, match=re.escape(PLANTED_REFUSED_MESSAGE)):
        deployed(profile, verve_planted="reranker_off")
    with pytest.raises(ValidationError, match=re.escape(PLANTED_REFUSED_MESSAGE)):
        WorkerSettings(
            _env_file=None,
            app_profile=profile,
            database_url=postgres_url(),
            database_url_direct=postgres_url(),
            verve_planted="reranker_off",
        )

    assert deployed(profile, verve_planted="").verve_planted == ()


def test_variables_are_named_from_the_environment_and_the_env_file_never_by_value(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    value = secrets.token_hex(8)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        f"LANGFUSE_HOST={value}\nLANGFUSE_EMPTY=\nOTHER={value}\n", encoding="utf-8"
    )
    monkeypatch.setenv("langfuse_release", value)
    monkeypatch.setenv("LANGFUSE_BLANK", "  ")

    names = variables_named("LANGFUSE_")

    assert names == ["LANGFUSE_HOST", "LANGFUSE_RELEASE"]
    assert value not in "".join(names)


def test_an_evaluation_run_may_use_half_of_each_limit_and_at_most_six_tenths() -> None:
    assert EvalSettings(_env_file=None).eval_live_share == DEFAULT_EVAL_LIVE_SHARE == 0.5
    assert EvalSettings(_env_file=None, eval_live_share=0.6).eval_live_share == 0.6
    for share in (0, 0.61, 1):
        with pytest.raises(ValidationError, match="eval_live_share"):
            EvalSettings(_env_file=None, eval_live_share=share)


def test_an_evaluation_run_refuses_any_langfuse_variable_by_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    value = secrets.token_hex(8)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", value)

    with pytest.raises(ValidationError, match="LANGFUSE_SECRET_KEY") as refused:
        EvalSettings(_env_file=None)
    assert value not in str(refused.value)

    monkeypatch.delenv("LANGFUSE_SECRET_KEY")
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        f"LANGFUSE_BASE_URL=https://{value}.example.com\n", encoding="utf-8"
    )
    with pytest.raises(ValidationError, match="LANGFUSE_BASE_URL"):
        EvalSettings(_env_file=None)
