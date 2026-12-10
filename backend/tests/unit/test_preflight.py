"""Preflight reporting helpers; the full rehearsal runs in the integration tests."""

import secrets

import psycopg
import pytest
from sqlalchemy.exc import OperationalError

from verve.ops.preflight import (
    PreflightCheck,
    PreflightError,
    PreflightReport,
    _describe,
    _run_step,
    _version_tuple,
)


def failing_step() -> str:
    raise PreflightError("migrations check: migrations pending")


def test_a_report_passes_only_when_every_check_passes() -> None:
    passed = PreflightCheck("server version", ok=True, detail="PostgreSQL 18.1")
    failed = PreflightCheck("pgvector", ok=False, detail="the vector extension is not available")

    assert PreflightReport((passed, passed)).ok
    assert not PreflightReport((passed, failed)).ok


def test_steps_report_their_detail() -> None:
    assert _run_step("bootstrap", lambda: "roles are in place") == PreflightCheck(
        "bootstrap", ok=True, detail="roles are in place"
    )


def test_failed_steps_report_why() -> None:
    assert _run_step("app readiness", failing_step) == PreflightCheck(
        "app readiness", ok=False, detail="PreflightError: migrations check: migrations pending"
    )


def test_descriptions_keep_the_first_line_and_hide_passwords() -> None:
    password = secrets.token_hex(8)
    error = psycopg.OperationalError(
        f'connection to "postgresql://verve:{password}@db/verve" failed\nDETAIL: more'
    )

    description = _describe(error)

    assert description == (
        'OperationalError: connection to "postgresql://verve:[redacted]@db/verve" failed'
    )


def test_descriptions_of_sqlalchemy_errors_use_the_driver_error() -> None:
    error = OperationalError("SELECT 1", {"password": "x"}, psycopg.OperationalError("refused"))

    assert _describe(error) == "OperationalError: refused"


def test_descriptions_of_empty_errors_name_the_type() -> None:
    assert _describe(OSError()) == "OSError: "


@pytest.mark.parametrize(
    ("version", "parsed"),
    [("0.8.1", (0, 8, 1)), ("0.10", (0, 10)), ("1.2.3.4", (1, 2, 3)), ("", ())],
)
def test_version_numbers_compare_as_tuples(version: str, parsed: tuple[int, ...]) -> None:
    assert _version_tuple(version) == parsed
