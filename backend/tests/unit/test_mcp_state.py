"""A confirmation's `requestState`: signed, bound to token, person and arguments, short-lived."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from verve.core.clock import unix_ms
from verve.mcp.state import (
    KEY_LABEL,
    MAX_STATE_LENGTH,
    StatePayload,
    StateRefused,
    open_state,
    sign_state,
    state_key,
)

NOW = datetime(2026, 10, 26, 6, 0, tzinfo=UTC)
KEY = state_key("a-jwt-secret-only-these-tests-use")
ARGS_SHA256 = hashlib.sha256(b"the arguments").hexdigest()
PREVIEW_SHA256 = hashlib.sha256(b"the preview").hexdigest()


def payload(**changes: object) -> StatePayload:
    values: dict[str, object] = {
        "a": uuid.uuid4(),
        "t": uuid.uuid4(),
        "u": uuid.uuid4(),
        "h": ARGS_SHA256,
        "p": PREVIEW_SHA256,
        "x": unix_ms(NOW + timedelta(minutes=15)),
    }
    return StatePayload.model_validate(values | changes)


def opened(
    raw: str,
    state: StatePayload,
    *,
    token_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    args_sha256: str | None = None,
    now: datetime = NOW,
) -> StatePayload:
    """Open `raw` with the checks of the call `state` was made for, or those given."""
    return open_state(
        raw,
        key=KEY,
        token_id=token_id or state.t,
        user_id=user_id or state.u,
        args_sha256=args_sha256 or state.h,
        now=now,
    )


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_a_signed_state_opens_to_the_same_payload() -> None:
    state = payload()

    raw = sign_state(state, key=KEY)

    assert opened(raw, state) == state
    assert raw.count(".") == 1


def test_the_key_is_an_hmac_of_the_label_under_the_jwt_secret() -> None:
    secret = "another-secret-for-this-test"

    assert state_key(secret) == hmac.new(secret.encode(), KEY_LABEL, hashlib.sha256).digest()
    assert KEY_LABEL == b"verve mcp request state v1"
    assert state_key(secret) != state_key(secret + "!")


def test_a_state_holds_ids_digests_and_an_expiry_only() -> None:
    state = payload()
    body, _ = sign_state(state, key=KEY).split(".")

    decoded = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))

    assert set(decoded) == {"v", "a", "t", "u", "h", "p", "x"}
    assert decoded["v"] == 1


def test_a_state_signed_with_another_key_is_refused() -> None:
    state = payload()
    raw = sign_state(state, key=state_key("some-other-deployment"))

    with pytest.raises(StateRefused, match="signature"):
        opened(raw, state)


def test_a_changed_payload_breaks_the_signature() -> None:
    state = payload()
    _, signature = sign_state(state, key=KEY).split(".")
    forged = state.model_copy(update={"x": state.x + 60_000})

    with pytest.raises(StateRefused, match="signature"):
        opened(f"{encode(forged.model_dump_json().encode())}.{signature}", forged)


def test_a_state_for_another_token_or_person_is_refused() -> None:
    state = payload()
    raw = sign_state(state, key=KEY)

    with pytest.raises(StateRefused, match="another token"):
        opened(raw, state, token_id=uuid.uuid4())
    with pytest.raises(StateRefused, match="another token"):
        opened(raw, state, user_id=uuid.uuid4())


def test_a_state_for_other_arguments_is_refused() -> None:
    state = payload()
    raw = sign_state(state, key=KEY)

    with pytest.raises(StateRefused, match="other arguments"):
        opened(raw, state, args_sha256=hashlib.sha256(b"something else").hexdigest())


def test_a_state_past_its_expiry_is_refused() -> None:
    state = payload(x=unix_ms(NOW))
    raw = sign_state(state, key=KEY)

    with pytest.raises(StateRefused, match="expired"):
        opened(raw, state)
    assert opened(raw, state, now=NOW - timedelta(milliseconds=1)) == state


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no-dot-at-all",
        "one.two.three",
        "not base64!.c2lnbmF0dXJl",
        "e30.",
        "x" * (MAX_STATE_LENGTH + 1),
    ],
)
def test_a_malformed_state_is_refused(raw: str) -> None:
    with pytest.raises(StateRefused):
        opened(raw, payload())


def test_a_signed_payload_of_another_shape_is_refused() -> None:
    body = json.dumps({"v": 2, "a": "x"}).encode()
    signature = hmac.new(KEY, body, hashlib.sha256).digest()
    state = payload()

    with pytest.raises(StateRefused, match="not one this server made"):
        opened(f"{encode(body)}.{encode(signature)}", state)


def test_a_payload_needs_hex_digests() -> None:
    with pytest.raises(ValueError, match="pattern"):
        payload(h="not-a-digest")
