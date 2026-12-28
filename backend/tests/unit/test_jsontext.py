"""Compact JSON text: the form of log lines, pagination cursors and request hashes."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest

from verve.core.jsontext import compact, plain


def test_output_is_compact_and_keeps_non_ascii_text() -> None:
    text = compact({"name": "Zoë Ångström", "list": [1, 2.5, None, True], "nested": {"a": {}}})
    assert text == '{"name":"Zoë Ångström","list":[1,2.5,null,true],"nested":{"a":{}}}'


def test_sorted_keys_give_one_canonical_form() -> None:
    first = compact({"b": 1, "a": {"d": 2, "c": 3}}, sort_keys=True)
    second = compact({"a": {"c": 3, "d": 2}, "b": 1}, sort_keys=True)
    assert first == second == '{"a":{"c":3,"d":2},"b":1}'


def test_ids_dates_and_times_are_written_as_their_standard_text() -> None:
    some_id = uuid.UUID("0193f6c2-7a1b-7c3d-8e4f-0123456789ab")
    moment = datetime(2026, 12, 25, 7, 30, 5, 120000, tzinfo=UTC)
    text = compact([some_id, date(2026, 12, 25), moment, time(9, 15)])
    assert json.loads(text) == [
        "0193f6c2-7a1b-7c3d-8e4f-0123456789ab",
        "2026-12-25",
        "2026-12-25T07:30:05.120000+00:00",
        "09:15:00",
    ]


def test_other_types_are_refused_as_json_refuses_them() -> None:
    with pytest.raises(TypeError, match="Decimal is not JSON serializable"):
        plain(Decimal("1.5"))
    with pytest.raises(TypeError):
        compact({"amount": Decimal("1.5")})


def test_a_custom_fallback_replaces_the_default() -> None:
    assert compact({"amount": Decimal("1.5")}, default=str) == '{"amount":"1.5"}'


def test_a_float_that_is_not_finite_is_written_as_null_as_orjson_did() -> None:
    value = {"b": [1.5, float("nan")], "a": {"x": float("inf"), "y": -float("inf")}, "c": 2}

    assert compact(value, sort_keys=True) == '{"a":{"x":null,"y":null},"b":[1.5,null],"c":2}'
    assert compact((float("nan"),)) == "[null]"
    assert compact(float("-inf")) == "null"


def test_a_circular_reference_is_still_refused_never_walked_forever() -> None:
    loop: list[object] = [float("nan")]
    loop.append(loop)
    plain_loop: list[object] = [1]
    plain_loop.append(plain_loop)

    with pytest.raises(ValueError, match=r"Out of range float|Circular reference"):
        compact(loop)
    with pytest.raises(ValueError, match="Circular reference"):
        compact(plain_loop)
