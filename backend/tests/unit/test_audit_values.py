"""Values stored in the audit log: plain JSON, secrets redacted, only what changed."""

import copy
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from verve.core.security import Role
from verve.modules.audit.service import REDACTED, SECRET_KEYS, changed_fields, jsonable
from verve.modules.org.models import EmployeeStatus


def test_nothing_stays_nothing() -> None:
    assert jsonable(None) is None


def test_values_become_plain_json() -> None:
    employee_id = uuid.UUID("01a17678-f166-75f5-a739-2518ee89d877")

    values = jsonable(
        {
            "employee_id": employee_id,
            "join_date": date(2026, 10, 26),
            "at": datetime(2026, 10, 26, 4, 30, 0, 123000, tzinfo=UTC),
            "annual_ctc": Decimal("1405000.00"),
            "status": EmployeeStatus.NOTICE,
            "role": Role.HR,
            "skills": ("Python", "SQL"),
            "count": 3,
            "active": True,
            "note": None,
        }
    )

    assert values == {
        "employee_id": str(employee_id),
        "join_date": "2026-10-26",
        "at": "2026-10-26T04:30:00.123000Z",
        "annual_ctc": "1405000.00",
        "status": "notice",
        "role": "hr",
        "skills": ["Python", "SQL"],
        "count": 3,
        "active": True,
        "note": None,
    }


@pytest.mark.parametrize("key", sorted(SECRET_KEYS))
def test_every_secret_key_is_redacted(key: str) -> None:
    assert jsonable({key: "example-passphrase-1234", "email": "priya.nair@example.com"}) == {
        key: REDACTED,
        "email": "priya.nair@example.com",
    }


def test_secrets_are_redacted_at_any_depth() -> None:
    values: dict[str, Any] = {
        "user": {"email": "priya.nair@example.com", "password_hash": "$argon2id$v=19$..."},
        "sessions": [{"refresh_token": "abc", "family": 1}, {"token_hash": b"\x00\x01"}],
        "nested": {"deeper": {"secret": {"even": "a mapping"}}},
    }

    assert jsonable(values) == {
        "user": {"email": "priya.nair@example.com", "password_hash": REDACTED},
        "sessions": [{"refresh_token": REDACTED, "family": 1}, {"token_hash": REDACTED}],
        "nested": {"deeper": {"secret": REDACTED}},
    }


@pytest.mark.parametrize("key", ["Password", "NEW_PASSWORD", "Refresh_Token"])
def test_secret_keys_are_redacted_in_any_case(key: str) -> None:
    assert jsonable({key: "example-passphrase-1234"}) == {key: REDACTED}


def test_keys_that_only_mention_a_secret_are_kept() -> None:
    # Counts and flags about secrets are useful in the log and reveal nothing.
    values = {"tokens_revoked": 3, "password_set": True, "has_password": False}

    assert jsonable(values) == values


def test_the_input_is_never_changed() -> None:
    values: dict[str, Any] = {
        "password": "example-passphrase-1234",
        "profile": {"token": "abc", "tags": ["a", {"secret": "b"}]},
    }
    original = copy.deepcopy(values)

    jsonable(values)

    assert values == original


def test_changed_fields_keep_only_what_changed() -> None:
    before = {"title": "Software Engineer", "grade": "L3", "skills": ["Python"], "phone": None}
    after = {"title": "Senior Software Engineer", "grade": "L3", "skills": ["Python", "SQL"]}

    assert changed_fields(before, after) == (
        {"title": "Software Engineer", "skills": ["Python"]},
        {"title": "Senior Software Engineer", "skills": ["Python", "SQL"]},
    )


def test_a_new_field_had_no_value_before() -> None:
    assert changed_fields({}, {"preferred_name": "Pri"}) == (
        {"preferred_name": None},
        {"preferred_name": "Pri"},
    )


def test_nothing_changed_gives_two_empty_mappings() -> None:
    same = {"title": "Software Engineer", "grade": "L3"}

    assert changed_fields(same, dict(same)) == ({}, {})
