"""What a span and a log line may carry: the attribute allow-list and the masking of text.

A span keeps only the attributes named in `ALLOWED_ATTRIBUTES`, with the type named there: ids
as text, names and enum values, counts and durations, flags. A text attribute must also have
the shape of what it names: an id is a UUID, a request id the middleware's own form, an error
class a class name, and anything else a lower-case name such as `get_leave_balances`,
`openai/gpt-oss-120b` or `tools/list`. A person's name, a sentence or a message has none of
these shapes, so it is dropped even under an allowed key.

`mask_text` hides emails, phone numbers, PAN and Aadhaar numbers, tokens, JWTs and the configured
secret values wherever they appear, and `redact_log_event` applies it to every string of every
log line, with the secret values the process registered (`use_secrets`).
"""

import re
from collections.abc import Collection, Mapping, MutableMapping
from typing import Any, Final

type SpanValue = str | int | bool
"""An attribute's value: text (ids as text, enum values), a count or a duration, or a flag."""

# Every attribute a span may carry, with its type; anything else is dropped.
ALLOWED_ATTRIBUTES: Final[Mapping[str, type[str] | type[int] | type[bool]]] = {
    "verve.run_id": str,
    "verve.mcp_call_id": str,
    "verve.request_id": str,
    "verve.thread_id": str,
    "verve.node": str,
    "verve.specialist": str,
    "verve.tool": str,
    "verve.effect": str,
    "verve.purpose": str,
    "verve.tier": str,
    "verve.model": str,
    "verve.provider": str,
    "verve.cassette": str,
    "verve.source": str,
    "verve.status": str,
    "verve.error_class": str,
    "verve.channel": str,
    "verve.mcp.method": str,
    "verve.mcp.protocol": str,
    "verve.guard.check": str,
    "verve.guard.action": str,
    "verve.tokens.input": int,
    "verve.tokens.output": int,
    "verve.latency_ms": int,
    "verve.attempt": int,
    "verve.results": int,
    "verve.degraded": bool,
}
# How many attributes a span lost to the allow-list, set by the exporter's second check.
REDACTED_KEYS: Final = "verve.redacted_keys"
# The spans Verve records; a span of any other name is never written.
SPAN_NAMES: Final = frozenset(
    {
        "mcp.request",
        "copilot.run",
        "copilot.node",
        "tool.call",
        "llm.call",
        "rag.retrieve",
        "analytics.answer",
    }
)
# The longest text an attribute keeps once masked.
TEXT_MAX: Final = 120
# Counts and durations are 64-bit, as every exporter stores them.
INT_MIN: Final = -(2**63)
INT_MAX: Final = 2**63 - 1

UUID_TEXT: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
REQUEST_ID_TEXT: Final = re.compile(r"[A-Za-z0-9._-]{8,64}")
CLASS_NAME_TEXT: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")
NAME_TEXT: Final = re.compile(r"[a-z0-9@][a-z0-9_.:/@+-]{0,119}")
# The shape a text attribute must have; a key not listed takes `NAME_TEXT`.
SHAPES: Final[Mapping[str, re.Pattern[str]]] = {
    "verve.run_id": UUID_TEXT,
    "verve.mcp_call_id": UUID_TEXT,
    "verve.thread_id": UUID_TEXT,
    "verve.request_id": REQUEST_ID_TEXT,
    "verve.error_class": CLASS_NAME_TEXT,
}
# A UUID holds nothing to mask, and its digits could pass for a number that masking hides.
UNMASKED_SHAPES: Final = frozenset({UUID_TEXT})

# The settings whose values are secrets, and the shortest value worth looking for.
SECRET_SETTINGS: Final = (
    "jwt_secret",
    "bff_shared_secret",
    "groq_api_key",
    "cloudflare_account_id",
    "cloudflare_api_token",
    "langfuse_public_key",
    "langfuse_secret_key",
    "metrics_token",
)
MIN_SECRET_LENGTH: Final = 16
SECRET_MASK: Final = "[secret]"  # noqa: S105 - what a secret value becomes, not a secret
# What masking replaces, in order: credentials first, then contact details and identity numbers.
# Numbers glued to a letter, a digit or a hyphen (inside an id, a date or a code) are left alone.
MASKS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"\beyJ[\w-]*\.[\w-]+\.[\w-]*"), "[jwt]"),
    (re.compile(r"\bbearer\s+[\w.~+/=-]{8,}", re.IGNORECASE), "Bearer [token]"),
    (re.compile(r"\bvrv_pat_[\w-]+"), "[token]"),
    (re.compile(r"\bgsk_[A-Za-z0-9]{8,}"), "[token]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    (re.compile(r"(?<![\w-])[A-Z]{5}[0-9]{4}[A-Z](?![\w-])", re.IGNORECASE), "[pan]"),
    (re.compile(r"(?<![\w+-])\+\d{1,3}[ -]?\d(?:[ -]?\d){6,13}(?![\w-])"), "[phone]"),
    (re.compile(r"(?<![\w-])\d{4}[ -]?\d{4}[ -]?\d{4}(?![\w-])"), "[aadhaar]"),
    (re.compile(r"(?<![\w-])[6-9]\d{4}[ -]?\d{5}(?![\w-])"), "[phone]"),
    (re.compile(r"(?<![\w-])(?:\(\d{3}\)\s?|\d{3}[ .-])?\d{3}[ .-]\d{4}(?![\w-])"), "[phone]"),
)
# Text with none of these cannot match a mask, so most text skips the patterns.
MAYBE_MASKED: Final = re.compile(r"[\d@]|eyJ|vrv_pat_|gsk_|bearer", re.IGNORECASE)
# Log keys whose values are never written at all.
DROPPED_LOG_KEYS: Final = re.compile(r"(?:proxy_)?authorization|(?:set_)?cookies?")


class _ProcessSecrets:
    """The secret values this process masks in its log lines, registered at startup."""

    values: tuple[str, ...] = ()


def configured_secrets(settings: object) -> tuple[str, ...]:
    """Return the secret values set in a process's settings, those long enough to look for.

    The settings are read by attribute, so any settings class works: a value is the JWT key,
    the web app's shared key, a provider's key, a Langfuse key or the metrics token, and only one
    of 16 characters or more counts (a shorter one would match ordinary text).

    Args:
        settings: The process's settings.

    Returns:
        The values, in a fixed order; never logged.
    """
    values: list[str] = []
    for name in SECRET_SETTINGS:
        value = getattr(settings, name, None)
        reveal = getattr(value, "get_secret_value", None)
        text = reveal() if callable(reveal) else value
        if isinstance(text, str) and len(text) >= MIN_SECRET_LENGTH:
            values.append(text)
    return tuple(values)


def use_secrets(values: Collection[str]) -> None:
    """Register the secret values every log line of this process is masked for.

    Args:
        values: The values; they replace any registered before.
    """
    _ProcessSecrets.values = tuple(value for value in values if len(value) >= MIN_SECRET_LENGTH)


def process_secrets() -> tuple[str, ...]:
    """Return the secret values this process registered."""
    return _ProcessSecrets.values


def mask_text(text: str, secrets: Collection[str] = ()) -> str:
    """Return `text` with personal data, credentials and the given secret values masked.

    Args:
        text: Any text.
        secrets: The configured secret values; they are compared as values, never logged.

    Returns:
        The masked text.
    """
    for secret in secrets:
        if len(secret) >= MIN_SECRET_LENGTH and secret in text:
            text = text.replace(secret, SECRET_MASK)
    if not MAYBE_MASKED.search(text):
        return text
    for pattern, mask in MASKS:
        text = pattern.sub(mask, text)
    return text


def allowed_value(key: str, value: object) -> SpanValue | None:
    """Return an attribute's value if the allow-list admits it under `key`, else `None`.

    Args:
        key: The attribute's key.
        value: Its value.

    Returns:
        The value when the key is allowed and the value has the key's type (and, for text, its
        shape); `None` otherwise.
    """
    kind = ALLOWED_ATTRIBUTES.get(key)
    if kind is bool:
        return value if isinstance(value, bool) else None
    if kind is int:
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value if INT_MIN <= value <= INT_MAX else None
    if kind is str and isinstance(value, str):
        return value if SHAPES.get(key, NAME_TEXT).fullmatch(value) else None
    return None


def allowed_attributes(attributes: Mapping[str, object]) -> dict[str, SpanValue]:
    """Return the attributes the allow-list admits, as a span is opened or added to.

    Args:
        attributes: The attributes a site gives.

    Returns:
        Those whose key is allowed and whose value has the key's type and shape.
    """
    kept: dict[str, SpanValue] = {}
    for key, value in attributes.items():
        allowed = allowed_value(key, value)
        if allowed is not None:
            kept[key] = allowed
    return kept


def redact_attributes(
    attributes: Mapping[str, object], secrets: Collection[str] = ()
) -> tuple[dict[str, SpanValue], int]:
    """Check a finished span's attributes again, masking and cutting what text is kept.

    Args:
        attributes: The span's attributes.
        secrets: The configured secret values.

    Returns:
        The attributes kept, and how many were dropped.
    """
    kept: dict[str, SpanValue] = {}
    for key, value in attributes.items():
        allowed = allowed_value(key, value)
        if allowed is None:
            continue
        if isinstance(allowed, str) and SHAPES.get(key, NAME_TEXT) not in UNMASKED_SHAPES:
            allowed = mask_text(allowed, secrets)[:TEXT_MAX]
        kept[key] = allowed
    return kept, len(attributes) - len(kept)


def redact_log_event(
    _logger: object, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Processor for structlog that masks every string value of a log event.

    It runs before the renderer, so no line is written unmasked: strings anywhere in the event
    (nested mappings and lists included) are masked with the process's secret values, and an
    `authorization` or `cookie` key is dropped with its value. Its types are structlog's,
    spelled out, so that tracing depends on nothing but the core and OpenTelemetry.
    """
    secrets = process_secrets()
    for key in list(event_dict):
        if _dropped(key):
            del event_dict[key]
        else:
            event_dict[key] = _masked(event_dict[key], secrets)
    return event_dict


def _dropped(key: object) -> bool:
    return DROPPED_LOG_KEYS.fullmatch(str(key).lower().replace("-", "_")) is not None


def _masked(value: object, secrets: tuple[str, ...]) -> object:
    """Return a log value with every string inside it masked."""
    if isinstance(value, str):
        return mask_text(value, secrets)
    if isinstance(value, Mapping):
        return {key: _masked(item, secrets) for key, item in value.items() if not _dropped(key)}
    if isinstance(value, list | tuple):
        return [_masked(item, secrets) for item in value]
    return value
