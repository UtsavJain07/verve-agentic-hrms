"""Compact JSON text, as Verve writes it in log lines, pagination cursors and request hashes.

The standard library's `json`, with the options that make its output compact (no spaces) and keep
non-ASCII characters as they are, and a default that writes ids, dates and times as their
canonical and ISO 8601 text. Sorted keys give a canonical form for hashing: the same data always
gives the same bytes. A float that is not finite (NaN, infinities) is written as `null`, as orjson
did and as JSON requires, so a log line stays valid JSON and a request's hash stays what it was.
One difference from orjson remains: a float below 1e-4 keeps Python's exponent form (`1e-05`).
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable
from datetime import date, datetime, time
from typing import Any


def plain(value: object) -> str:
    """Return the JSON text form of an id, a date or a time.

    Args:
        value: The value `json` cannot write itself.

    Returns:
        A UUID's canonical form, or a date's or time's ISO 8601 form.

    Raises:
        TypeError: For any other type, as `json` does.
    """
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def compact(
    value: object, *, sort_keys: bool = False, default: Callable[[Any], Any] = plain
) -> str:
    """Return `value` as compact JSON text.

    Args:
        value: Data of JSON types, ids, dates and times.
        sort_keys: Sort every object's keys, for a canonical form.
        default: Writes what `json` cannot; `plain` by default.

    Returns:
        The JSON text, without spaces, non-ASCII characters unescaped, and `null` for a float
        that is not finite.
    """
    try:
        return _dumps(value, sort_keys=sort_keys, default=default)
    except ValueError:
        # A non-finite float (or a circular reference, which is refused again below).
        return _dumps(_finite(value, set()), sort_keys=sort_keys, default=default)


def _dumps(value: object, *, sort_keys: bool, default: Callable[[Any], Any]) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=sort_keys,
        default=default,
        allow_nan=False,
    )


def _finite(value: object, seen: set[int]) -> object:
    """Return `value` with every float that is not finite replaced by `None`."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if not isinstance(value, dict | list | tuple) or id(value) in seen:
        return value
    seen.add(id(value))
    if isinstance(value, dict):
        return {key: _finite(item, seen) for key, item in value.items()}
    return [_finite(item, seen) for item in value]
