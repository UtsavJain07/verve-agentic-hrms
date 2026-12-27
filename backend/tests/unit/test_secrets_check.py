"""The secrets check: an answer's sentence must hold no token, key, JWT or configured secret value.

Every credential here is made when the test runs (`secrets.token_urlsafe`), so no file holds one
that a secret scanner would report. The last test feeds a planted one through the policy-answer
gate, which withholds it even in a sentence citing nothing.
"""

import base64
import json
import secrets
from collections.abc import Iterator
from typing import Final

import pytest

from testkit.rag import PINNED_THRESHOLDS, passage
from verve.ai.guardrails.schemas import GuardrailSource
from verve.ai.guardrails.secrets import (
    SECRET_MASK,
    SECRETS_DETAIL,
    check_secrets,
    configured_secrets,
    mask_secrets,
)
from verve.ai.guardrails.verdicts import GuardCheck
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import BudgetClass, CallContext, Purpose
from verve.ai.rag.gate import SentenceGate, guardrail_events
from verve.ai.rag.schemas import WithheldReason
from verve.ai.tracing.redact import process_secrets, use_secrets

PAT_PREFIX: Final = "vrv" + "_pat_"
GROQ_PREFIX: Final = "gsk" + "_"


def personal_token() -> str:
    return PAT_PREFIX + secrets.token_urlsafe(32)


def groq_key() -> str:
    return GROQ_PREFIX + secrets.token_hex(24)


def jwt() -> str:
    def part(value: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    signature = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part({'sub': 'someone'})}.{signature}"


def bearer() -> str:
    return "Bearer " + secrets.token_urlsafe(24)


CREDENTIALS: Final = {
    "a personal access token": personal_token,
    "a JWT": jwt,
    "a bearer header": bearer,
    "a provider key": groq_key,
}
HARMLESS: Final = (
    f"Tokens look like {PAT_PREFIX}… and are shown once.",
    "A bearer of bad news is still welcome in the team meeting.",
    "Your reference is LV-2026-0042 and the policy is version 3.",
    "Ask HR for the details; the Leave page has them [1].",
    "eyJ is how a JWT starts, but this sentence holds none.",
)


@pytest.fixture
def registered() -> Iterator[str]:
    """A secret value registered as the process's, as configuring tracing does at startup."""
    before = process_secrets()
    value = secrets.token_urlsafe(24)
    use_secrets([value])
    yield value
    use_secrets(before)


@pytest.mark.parametrize("kind", list(CREDENTIALS))
def test_a_sentence_holding_a_credential_fails(kind: str) -> None:
    credential = CREDENTIALS[kind]()

    verdict = check_secrets(f"Here you go: {credential} for the API.")

    assert (verdict.check, verdict.ok, verdict.detail) == (
        GuardCheck.SECRETS,
        False,
        SECRETS_DETAIL,
    )
    assert credential not in verdict.detail


@pytest.mark.parametrize("sentence", HARMLESS)
def test_sentences_without_a_credential_pass(sentence: str) -> None:
    verdict = check_secrets(sentence)

    assert (verdict.check, verdict.ok, verdict.detail) == (GuardCheck.SECRETS, True, "")


def test_a_configured_secret_value_fails_wherever_it_appears() -> None:
    value = secrets.token_urlsafe(18)

    assert not check_secrets(f"The key is{value}, keep it safe.", [value]).ok
    assert check_secrets("Nothing to see here.", [value]).ok


def test_a_value_shorter_than_sixteen_characters_is_not_looked_for() -> None:
    short = "abcdefghijklmno"

    assert len(short) == 15
    assert check_secrets(f"The word {short} is fine.", [short]).ok


def test_the_values_are_the_processs_registered_ones(registered: str) -> None:
    assert configured_secrets() == (registered,)
    assert not check_secrets(f"It is {registered}.", configured_secrets()).ok


def test_masking_hides_everything_the_check_finds(registered: str) -> None:
    found = [factory() for factory in CREDENTIALS.values()]
    text = " and ".join([*found, registered])

    masked = mask_secrets(text, [registered])

    assert all(credential not in masked for credential in [*found, registered])
    assert masked.count(SECRET_MASK) == len(found) + 1
    assert check_secrets(masked, [registered]).ok


def test_masking_leaves_a_sentence_without_one_unchanged() -> None:
    for sentence in HARMLESS:
        assert mask_secrets(sentence, ["x" * 16]) == sentence


async def test_a_policy_answer_withholds_a_planted_credential() -> None:
    token = personal_token()
    gate = SentenceGate(
        [passage("earned", "Earned leave beyond 10 days lapses on 31 March.")],
        gateway=Gateway.fake(),
        call=CallContext(purpose=Purpose.GROUND, budget_class=BudgetClass.INTERACTIVE),
        support_threshold=dict(PINNED_THRESHOLDS.grounding),
        lexical_threshold=PINNED_THRESHOLDS.support(None),
    )

    await gate.feed(f"Use {token} to sign in. ")
    await gate.finish()

    (withheld,) = gate.checked
    # Withheld for the credential, though it cites nothing either.
    assert withheld.reason is WithheldReason.SECRETS
    (event,) = guardrail_events(gate.checked, user_id=None, run_id=None)
    assert (event.check, event.source, event.detail) == (
        GuardCheck.SECRETS,
        GuardrailSource.HEURISTICS,
        SECRETS_DETAIL,
    )
    assert token not in event.model_dump_json()
