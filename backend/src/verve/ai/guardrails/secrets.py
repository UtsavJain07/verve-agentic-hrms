"""The secrets check: an answer's sentence must hold no credential.

A sentence fails when it holds a personal access token (`vrv_pat_…`), a JWT, a bearer token, a
Groq key, or one of the configured secret values of 16 characters or more (the JWT key, the web
app's shared key, the providers' keys), compared as values and never logged. The check is pure.
`mask_secrets` hides the same things, for the feedback a regeneration sends back to the model,
so a withheld credential never reaches a model or a recording.
"""

import re
from collections.abc import Collection
from typing import Final

from verve.ai.guardrails.verdicts import GuardCheck, Verdict, passing
from verve.ai.tracing.redact import MIN_SECRET_LENGTH, process_secrets

SECRET_PATTERNS: Final = (
    re.compile(r"vrv_pat_[A-Za-z0-9_-]{20,}"),
    re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"),
    re.compile(r"Bearer\s+\S{20,}"),
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
)
SECRETS_DETAIL: Final = "holds a credential"
SECRET_MASK: Final = "[credential]"  # noqa: S105 - what a credential becomes, not a secret


def configured_secrets() -> tuple[str, ...]:
    """The secret values this process registered at startup (with its tracing and logging)."""
    return process_secrets()


def _values(secrets: Collection[str]) -> list[str]:
    return [value for value in secrets if len(value) >= MIN_SECRET_LENGTH]


def check_secrets(sentence: str, secrets: Collection[str] = ()) -> Verdict:
    """Check that a sentence holds no token, key, JWT or configured secret value.

    Args:
        sentence: One sentence of an answer.
        secrets: The configured secret values; shorter than 16 characters, a value is ignored.

    Returns:
        A failing `secrets` verdict when the sentence holds one; a passing one otherwise. The
        detail never quotes what was found.
    """
    found = any(pattern.search(sentence) for pattern in SECRET_PATTERNS) or any(
        value in sentence for value in _values(secrets)
    )
    if found:
        return Verdict(check=GuardCheck.SECRETS, ok=False, detail=SECRETS_DETAIL)
    return passing(GuardCheck.SECRETS)


def mask_secrets(text: str, secrets: Collection[str] = ()) -> str:
    """Return `text` with everything `check_secrets` looks for replaced by `[credential]`."""
    for value in _values(secrets):
        text = text.replace(value, SECRET_MASK)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(SECRET_MASK, text)
    return text
