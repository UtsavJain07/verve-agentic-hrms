"""Migration lookups and the SQL the migrations produce, without a database."""

import re
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from verve.modules.events.models import Topic
from verve.modules.events.service import NOTIFIED_TOPICS
from verve.ops import migrations
from verve.ops.migrations import ALEMBIC_INI, alembic_config, head_revision, known_revisions


@pytest.fixture
def uncached_revisions() -> Iterator[None]:
    head_revision.cache_clear()
    known_revisions.cache_clear()
    yield
    head_revision.cache_clear()
    known_revisions.cache_clear()


def test_the_migrations_run_from_0001_to_the_analytics_questions() -> None:
    assert head_revision() == "0035"
    assert known_revisions() == frozenset({f"{number:04d}" for number in range(1, 36)})


def test_alembic_config_points_at_the_url_when_given() -> None:
    url = f"postgresql://verve_owner:{secrets.token_hex(8)}@127.0.0.1:1/verve"

    assert alembic_config(url).attributes["database_url"] == url
    assert "database_url" not in alembic_config().attributes
    assert alembic_config().config_file_name == str(ALEMBIC_INI)


@pytest.mark.usefixtures("uncached_revisions")
def test_a_build_without_migrations_fails_loudly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "versions").mkdir()
    empty = Config()
    empty.set_main_option("script_location", str(tmp_path))
    monkeypatch.setattr(migrations, "alembic_config", lambda: empty)

    with pytest.raises(RuntimeError, match="No migrations found"):
        head_revision()


def test_offline_mode_prints_the_migration_sql(capsys: pytest.CaptureFixture[str]) -> None:
    # Offline mode renders SQL without connecting; nothing listens on port 1.
    url = f"postgresql://verve_owner:{secrets.token_hex(8)}@127.0.0.1:1/verve"

    command.upgrade(alembic_config(url), "head", sql=True)

    output = capsys.readouterr().out
    assert "CREATE SCHEMA app AUTHORIZATION verve_owner;" in output
    assert "CREATE SCHEMA analytics AUTHORIZATION analytics_owner;" in output
    assert "GRANT SELECT ON public.alembic_version TO verve_app;" in output
    assert "INSERT INTO public.alembic_version (version_num) VALUES ('0001')" in output
    assert "SET version_num='0035'" in output
    # The job queue's schema is printed as it is, inside its own schema.
    assert "SET LOCAL search_path = procrastinate;" in output
    assert "CREATE TABLE procrastinate_jobs" in output
    assert "CONSTRAINT ex_leave_requests_overlap EXCLUDE USING gist" in output


def test_row_level_security_is_enabled_but_not_forced(capsys: pytest.CaptureFixture[str]) -> None:
    # The owner runs migrations, the seed and restores; a forced policy would block them.
    url = f"postgresql://verve_owner:{secrets.token_hex(8)}@127.0.0.1:1/verve"

    command.upgrade(alembic_config(url), "head", sql=True)

    output = capsys.readouterr().out
    assert "ENABLE ROW LEVEL SECURITY" in output
    assert "FORCE ROW LEVEL SECURITY" not in output


def test_the_recruiting_ai_topics_join_the_outbox_but_no_list_of_kinds(
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = f"postgresql://verve_owner:{secrets.token_hex(8)}@127.0.0.1:1/verve"

    command.upgrade(alembic_config(url), "0026:0027", sql=True)

    output = capsys.readouterr().out
    (topics,) = re.findall(r"ck_domain_events_topic CHECK \(topic IN \(([^)]*)\)\)", output)
    (kinds,) = re.findall(r"ck_notifications_kind CHECK \(kind IN \(([^)]*)\)\)", output)
    assert re.findall(r"'([^']*)'", topics) == list(Topic)
    assert re.findall(r"'([^']*)'", kinds) == list(NOTIFIED_TOPICS)
