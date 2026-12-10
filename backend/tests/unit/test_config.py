"""Settings: profile rules, URL validation, and the shared `.env` file."""

import os
import re
import secrets
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import BaseSettings

from verve.core.config import (
    ANCHOR_REQUIRED_MESSAGE,
    DATABASE_REQUIRED_MESSAGE,
    ENV_SETTINGS,
    AdminSettings,
    AppProfile,
    CommonSettings,
    LlmMode,
    OwnerSettings,
    Settings,
    read_secret,
    url_scheme,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
ANCHOR = date(2026, 10, 26)
SETTINGS_CLASSES = (CommonSettings, Settings, OwnerSettings, AdminSettings)


def postgres_url(scheme: str = "postgresql") -> str:
    return f"{scheme}://verve_app:{secrets.token_hex(8)}@db.example.com:5432/verve"


def test_test_runs_never_see_a_local_env_file() -> None:
    assert all(cls.model_config.get("env_file") is None for cls in SETTINGS_CLASSES)
    assert Path.cwd() != REPO_ROOT
    assert not Path(".env").exists()
    assert not {"APP_PROFILE", "DATABASE_URL", "NEON_PREFLIGHT_URL"} & set(os.environ)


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
    url = postgres_url()
    monkeypatch.setenv("APP_PROFILE", "demo")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("web_concurrency", "4")

    settings = Settings(_env_file=None)

    assert settings.app_profile is AppProfile.DEMO
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url
    assert settings.web_concurrency == 4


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
        Settings(_env_file=None, app_profile=profile)


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_demo_and_prod_serve_https_without_docs(profile: AppProfile) -> None:
    settings = Settings(_env_file=None, app_profile=profile, database_url=postgres_url())

    assert settings.hsts_enabled
    assert not settings.docs_enabled
    assert not settings.clock_frozen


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


def test_owner_and_admin_settings_require_their_urls() -> None:
    with pytest.raises(ValidationError, match="database_url_direct"):
        OwnerSettings(_env_file=None)
    with pytest.raises(ValidationError, match="database_admin_url"):
        AdminSettings(_env_file=None)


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
