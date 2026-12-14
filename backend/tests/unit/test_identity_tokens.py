"""Token lifetimes: whole seconds that a client counts from its own clock."""

from datetime import timedelta
from typing import Any, Final

import pytest
from pydantic import ValidationError

from verve.modules.identity.schemas import TokenPair
from verve.modules.identity.service import whole_seconds

LIFETIMES: Final = ("access_expires_in", "refresh_expires_in")
# A pair as a sign-in on the frozen clock answers it: the instants lie at the anchor date.
PAIR: Final[dict[str, Any]] = {
    "access_token": "fake-access",
    "access_expires_at": "2026-10-26T04:45:00.000Z",
    "access_expires_in": 900,
    "refresh_token": "fake-refresh",
    "refresh_expires_at": "2026-11-02T04:30:00.000Z",
    "refresh_expires_in": 604_800,
    "user": {
        "user_id": "01a17678-0000-7000-8000-000000000001",
        "email": "priya.nair@example.com",
        "role": "employee",
        "employee": None,
        "permissions": [],
    },
}


@pytest.mark.parametrize(
    ("span", "seconds"),
    [
        (timedelta(minutes=15), 900),
        (timedelta(days=7), 604_800),
        # A successor handed out again 29 seconds and a few milliseconds after it was issued.
        (timedelta(days=7) - timedelta(seconds=29, milliseconds=3), 604_770),
        (timedelta(milliseconds=999), 0),
        (timedelta(seconds=-5), 0),
    ],
)
def test_lifetimes_are_whole_seconds_rounded_down_and_never_negative(
    span: timedelta, seconds: int
) -> None:
    assert whole_seconds(span) == seconds


def test_the_client_schema_requires_both_lifetimes_as_whole_seconds() -> None:
    schema = TokenPair.model_json_schema()

    for field in LIFETIMES:
        assert field in schema["required"]
        assert schema["properties"][field]["type"] == "integer"
        assert schema["properties"][field]["minimum"] == 0


@pytest.mark.parametrize("field", LIFETIMES)
@pytest.mark.parametrize("value", [-1, 1.5, None])
def test_a_pair_refuses_a_lifetime_that_is_not_whole_seconds(field: str, value: object) -> None:
    TokenPair.model_validate(PAIR)

    with pytest.raises(ValidationError):
        TokenPair.model_validate(PAIR | {field: value})
