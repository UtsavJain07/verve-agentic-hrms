"""The `requestState` of an input-required result: what the retry must match, signed.

The state is `base64url(json) + "." + base64url(HMAC-SHA256(json))`. Its payload names the
change, the token, the person, a digest of the arguments, a digest of the preview and an expiry;
it holds no personal data. The retry is refused unless the signature, version and expiry hold
and the token, person and arguments are the same. A change runs once because of its row's status,
read under a lock, not because of the state.

The signing key is derived from `JWT_SECRET` (HMAC-SHA256 of a fixed label), so no new secret is
needed and a state signed by one deployment never opens in another.
"""

import base64
import binascii
import hashlib
import hmac
import uuid
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from verve.core.clock import unix_ms

STATE_VERSION: Final = 1
SHA256_PATTERN: Final = r"^[0-9a-f]{64}$"
# The label the state's key is derived under, so the key differs from every other use of it.
KEY_LABEL: Final = b"verve mcp request state v1"
SEPARATOR: Final = "."
# A state is a few hundred characters; anything far longer is refused before it is decoded.
MAX_STATE_LENGTH: Final = 1024


class StateRefused(Exception):
    """A returned state that fails a check: forged, stale, or for another call."""


class StatePayload(BaseModel):
    """What a state carries, in short names to keep it small.

    Attributes:
        v: The payload's version.
        a: The change's id.
        t: The token's id.
        u: The person's user id.
        h: The SHA-256 of the call's arguments.
        p: The SHA-256 of the preview the person was shown.
        x: When it expires, in Unix milliseconds.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    v: Literal[1] = STATE_VERSION
    a: uuid.UUID
    t: uuid.UUID
    u: uuid.UUID
    h: str = Field(pattern=SHA256_PATTERN)
    p: str = Field(pattern=SHA256_PATTERN)
    x: int = Field(ge=0)


def state_key(jwt_secret: str) -> bytes:
    """Return the key states are signed with, derived from the JWT secret.

    Args:
        jwt_secret: The application's `JWT_SECRET`.

    Returns:
        HMAC-SHA256 of the label `verve mcp request state v1` under the secret.
    """
    return hmac.new(jwt_secret.encode(), KEY_LABEL, hashlib.sha256).digest()


def sign_state(payload: StatePayload, *, key: bytes) -> str:
    """Return the signed state for a payload.

    Args:
        payload: What the retry must match.
        key: The signing key (`state_key`).

    Returns:
        `base64url(json)` and `base64url(signature)`, joined by a dot.
    """
    body = payload.model_dump_json().encode()
    return f"{_encode(body)}{SEPARATOR}{_encode(_signature(key, body))}"


def open_state(  # noqa: PLR0913 - the state, its key, and each thing it must match
    raw: str,
    *,
    key: bytes,
    token_id: uuid.UUID,
    user_id: uuid.UUID,
    args_sha256: str,
    now: datetime,
) -> StatePayload:
    """Check a returned state and return its payload; the signature is compared in constant time.

    Args:
        raw: The state the client sent back.
        key: The signing key (`state_key`).
        token_id: The token the retry came with.
        user_id: That token's person.
        args_sha256: The digest of the retry's arguments.
        now: The business time the expiry is judged at.

    Returns:
        The payload.

    Raises:
        StateRefused: If the state is malformed, its signature or version is wrong, it expired,
            or it was made for another token, person or arguments.
    """
    body = _verified_body(raw, key)
    try:
        payload = StatePayload.model_validate_json(body)
    except ValidationError as invalid:
        raise StateRefused("The state is not one this server made.") from invalid
    if payload.x <= unix_ms(now):
        raise StateRefused("The state expired.")
    if payload.t != token_id or payload.u != user_id:
        raise StateRefused("The state belongs to another token.")
    if not hmac.compare_digest(payload.h, args_sha256):
        raise StateRefused("The state was made for other arguments.")
    return payload


def _verified_body(raw: str, key: bytes) -> bytes:
    """Return a state's JSON once its signature checks out."""
    if len(raw) > MAX_STATE_LENGTH or raw.count(SEPARATOR) != 1:
        raise StateRefused("The state is not one this server made.")
    encoded_body, encoded_signature = raw.split(SEPARATOR)
    try:
        body = _decode(encoded_body)
        signature = _decode(encoded_signature)
    except (binascii.Error, ValueError) as invalid:
        raise StateRefused("The state is not one this server made.") from invalid
    if not hmac.compare_digest(signature, _signature(key, body)):
        raise StateRefused("The state's signature is wrong.")
    return body


def _signature(key: bytes, body: bytes) -> bytes:
    return hmac.new(key, body, hashlib.sha256).digest()


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    # Only the URL-safe alphabet, so a decoder that skips other characters cannot be fooled.
    if not text or text.strip("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
