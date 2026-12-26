"""A request's replica: a repeat of the same prompt is recorded apart, and nothing earlier moves.

The fairness audit screens each resume twice, unchanged, to measure how much the score moves
when nothing changes. The second call differs from the first only by `replica=1`, which enters
the recording's digest; `replica=0`, every request made before replicas existed, adds nothing.
So every committed recording is rebuilt here from an `LLMRequest` and must come back byte for
byte, under the same digest.
"""

import datetime as dt
import json
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from testkit.ai import ManualTicker, prompt, prompts_with
from verve.ai.llm import Gateway
from verve.ai.llm.cassettes import (
    CHAT,
    ChatRecording,
    FileCassetteStore,
    canonical_sha256,
    chat_files,
    chat_request,
    read_chat_file,
)
from verve.ai.llm.providers.base import ProviderCall
from verve.ai.llm.providers.groq import request_body
from verve.ai.llm.registry import load_registry
from verve.ai.llm.types import (
    BudgetClass,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
    ToolCall,
    ToolSpec,
    Usage,
)
from verve.core.config import RecordSource

REPOSITORY: Final = Path(__file__).resolve().parents[3]
CASSETTES: Final = REPOSITORY / "evals" / "cassettes"
COMMITTED: Final = sorted(
    path for suite in sorted(CASSETTES.iterdir()) if suite.is_dir() for path in chat_files(suite)
)
PROMPT_SHA256: Final = "0" * 64
MESSAGES: Final = (
    Message(role=MessageRole.SYSTEM, content="Score the resume against the rubric."),
    Message(role=MessageRole.USER, content="Built payment services in Go for four years."),
)
TEST_PROMPT: Final = "test.replica"


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: int


def screening_request(**values: Any) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.SCREEN,
        tier=Tier.STRONG,
        prompt=PromptRef(id=TEST_PROMPT, version=1, variables={"resume": "Go, Postgres"}),
        budget_class=BudgetClass.BACKGROUND,
        **values,
    )


def rebuilt(request: dict[str, Any]) -> LLMRequest:
    """Return an `LLMRequest` that asks for what a recorded canonical request holds."""
    tier = request["tier"]
    return LLMRequest(
        purpose=Purpose(request["purpose"]),
        tier=None if tier is None else Tier(tier),
        model=request["model"],
        prompt=PromptRef(id=request["prompt"]["id"], version=request["prompt"]["version"]),
        tools=[ToolSpec.model_validate(tool) for tool in request["tools"]],
        temperature=request["temperature"],
        max_output_tokens=request["max_output_tokens"],
        budget_class=BudgetClass.EVAL,
        replica=request.get("replica", 0),
    )


def rebuilt_messages(request: dict[str, Any]) -> list[Message]:
    return [
        Message(
            role=MessageRole(message["role"]),
            content=message["content"],
            tool_call_id=message.get("tool_call_id"),
            tool_calls=[ToolCall.model_validate(call) for call in message.get("tool_calls", [])],
        )
        for message in request["messages"]
    ]


def recording(text: str) -> ChatRecording:
    return ChatRecording(
        text=text,
        deltas=(text,),
        tool_calls=(),
        finish_reason="stop",
        usage=Usage(input_tokens=60, output_tokens=8),
        provider="fake",
        model="fake/chat-v1",
        source=RecordSource.FAKE,
    )


def ticker_on(day: str) -> ManualTicker:
    return ManualTicker(dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), tzinfo=dt.UTC))


def test_the_committed_recordings_are_all_there() -> None:
    suites = {path.parent.parent.name for path in COMMITTED}

    assert {"agent-dev", "e2e", "memory", "rag-dev", "screening-dev"} <= suites
    assert len(COMMITTED) > 200


def test_the_fairness_audits_repeats_are_among_them() -> None:
    repeats = [path for path in COMMITTED if "replica" in read_chat_file(path).request]

    assert {path.parent.parent.name for path in repeats} == {"e2e", "screening-dev"}


@pytest.mark.parametrize(
    "path", COMMITTED, ids=lambda path: f"{path.parent.parent.name}/{path.stem[:12]}"
)
def test_every_committed_recording_keeps_its_digest_and_its_bytes(
    path: Path, tmp_path: Path
) -> None:
    recorded = read_chat_file(path)
    request = recorded.request
    canonical = chat_request(
        rebuilt(request),
        prompt_sha256=request["prompt"]["sha256"],
        messages=rebuilt_messages(request),
        response_schema=request["response_schema"],
    )
    suite = path.parent.parent.name
    store = FileCassetteStore(tmp_path, suite, ticker=ticker_on(recorded.recorded_on))

    store.put_chat(canonical, recorded.recording)

    assert request.get("replica", 1) > 0, "a first request records no replica"
    assert canonical == request
    assert canonical_sha256(canonical) == path.stem
    assert (tmp_path / suite / CHAT / path.name).read_bytes() == path.read_bytes()


def test_a_first_request_adds_nothing_to_its_canonical_form() -> None:
    plain = chat_request(screening_request(), prompt_sha256=PROMPT_SHA256, messages=MESSAGES)
    first = chat_request(
        screening_request(replica=0), prompt_sha256=PROMPT_SHA256, messages=MESSAGES
    )

    assert "replica" not in plain
    assert first == plain


def test_each_repeat_is_its_own_recording() -> None:
    digests = [
        canonical_sha256(
            chat_request(
                screening_request(replica=replica), prompt_sha256=PROMPT_SHA256, messages=MESSAGES
            )
        )
        for replica in (0, 1, 2)
    ]
    second = chat_request(
        screening_request(replica=1), prompt_sha256=PROMPT_SHA256, messages=MESSAGES
    )

    assert len(set(digests)) == len(digests)
    assert second["replica"] == 1
    assert {key: value for key, value in second.items() if key != "replica"} == chat_request(
        screening_request(), prompt_sha256=PROMPT_SHA256, messages=MESSAGES
    )


@pytest.mark.parametrize("replica", [-1, 1.5, "one"])
def test_a_replica_is_a_whole_number_from_zero(replica: object) -> None:
    with pytest.raises(ValidationError):
        screening_request(replica=replica)


def test_a_store_keeps_the_first_answer_and_the_repeat_apart(tmp_path: Path) -> None:
    store = FileCassetteStore(tmp_path, "screening-dev", ticker=ticker_on("2026-12-14"))
    first, repeat = (
        chat_request(
            screening_request(replica=replica), prompt_sha256=PROMPT_SHA256, messages=MESSAGES
        )
        for replica in (0, 1)
    )

    store.put_chat(first, recording('{"score": 2}'))
    store.put_chat(repeat, recording('{"score": 3}'))

    assert store.get_chat(first) == recording('{"score": 2}')
    assert store.get_chat(repeat) == recording('{"score": 3}')
    assert len(chat_files(tmp_path / "screening-dev")) == 2


@pytest.mark.parametrize("stream", [False, True])
def test_the_replica_never_reaches_a_provider(stream: bool) -> None:
    model = load_registry().models["openai/gpt-oss-120b"]
    bodies = [
        request_body(
            ProviderCall(
                request=screening_request(replica=replica), model=model, messages=MESSAGES
            ),
            stream=stream,
        )
        for replica in (0, 1)
    ]

    assert bodies[0] == bodies[1]
    assert "replica" not in json.dumps(bodies[1])


async def test_the_gateway_files_a_repeat_under_its_own_digest() -> None:
    seen: list[int] = []

    def score(request: LLMRequest) -> str:
        seen.append(request.replica)
        return '{"score": 2}'

    gateway = Gateway.fake(
        scripts={Purpose.SCREEN: score},
        prompts=prompts_with(
            prompt(TEST_PROMPT, tier="strong", purpose="screen", variables=["resume"])
        ),
    )

    first = await gateway.complete(screening_request())
    repeat = await gateway.complete(screening_request(replica=1))

    assert seen == [0, 1]
    assert first.request_sha256 is not None
    assert repeat.request_sha256 is not None
    assert first.request_sha256 != repeat.request_sha256


async def test_a_repair_of_a_repeat_is_still_the_repeat() -> None:
    answers = iter(["not json", '{"score": 1}'])
    seen: list[int] = []

    def score(request: LLMRequest) -> str:
        seen.append(request.replica)
        return next(answers)

    gateway = Gateway.fake(
        scripts={Purpose.SCREEN: score},
        prompts=prompts_with(
            prompt(TEST_PROMPT, tier="strong", purpose="screen", variables=["resume"])
        ),
    )

    answer = await gateway.structured(screening_request(replica=1), Verdict)

    assert answer.repaired
    assert answer.value == Verdict(score=1)
    assert seen == [1, 1]
