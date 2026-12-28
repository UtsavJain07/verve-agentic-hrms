"""The words the recruiting AI, Ask your data and safety add: purposes, specialist, scope."""

import re
import secrets

import pytest
from alembic import command

from verve.ai.llm.types import Purpose
from verve.ai.tools.base import Scope, Specialist
from verve.ops.migrations import alembic_config


def test_parsing_screening_sql_the_guard_and_safety_are_purposes_of_their_own() -> None:
    added = [Purpose.PARSE, Purpose.SCREEN, Purpose.SQL, Purpose.GUARD, Purpose.SAFETY]

    assert [purpose.value for purpose in added] == ["parse", "screen", "sql", "guard", "safety"]
    assert list(Purpose)[-6:-1] == added


def test_judging_an_evaluation_answer_is_the_last_purpose() -> None:
    assert Purpose("judge") is Purpose.JUDGE
    assert list(Purpose)[-1] is Purpose.JUDGE


def test_the_usage_log_already_accepts_every_purpose(capsys: pytest.CaptureFixture[str]) -> None:
    # Offline mode renders the revision that created the log without connecting.
    url = f"postgresql://verve_owner:{secrets.token_hex(8)}@127.0.0.1:1/verve"

    command.upgrade(alembic_config(url), "0018:0019", sql=True)

    (listed,) = re.findall(
        r"ck_llm_calls_purpose CHECK \(purpose IN \(([^)]*)\)\)", capsys.readouterr().out
    )
    assert set(Purpose) <= set(re.findall(r"'([^']*)'", listed))


def test_analytics_is_a_specialist_with_a_read_scope_of_its_own() -> None:
    assert Specialist("analytics") is Specialist.ANALYTICS
    assert Scope("analytics.read") is Scope.ANALYTICS_READ
    assert list(Specialist)[-1] is Specialist.ANALYTICS
