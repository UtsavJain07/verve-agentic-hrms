"""Recordings: the store that holds none, the canonical forms calls are found by, and misses."""

import hashlib
import json
import uuid
from typing import Final

from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.cassettes import (
    CASSETTE_FORMAT,
    MISS_TEXT_CHARACTERS,
    CassetteStore,
    ChatRecording,
    EmptyCassetteStore,
    canonical_sha256,
    chat_request,
    chat_request_sha256,
    embed_miss,
    embed_request,
    rerank_miss,
    rerank_request,
    text_sha256,
)
from verve.ai.llm.types import (
    BudgetClass,
    EmbedKind,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
    Usage,
)
from verve.core.config import RecordSource

PROMPT_SHA256: Final = "0" * 64
MESSAGES: Final = (Message(role=MessageRole.USER, content="How many sick days a year?"),)


def request(**values: object) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.ANSWER,
        tier=Tier.STRONG,
        prompt=PromptRef(id="knowledge.answer", version=1, variables={"question": "x"}),
        budget_class=BudgetClass.INTERACTIVE,
        **values,  # type: ignore[arg-type]
    )


def test_the_empty_store_misses_everything_and_keeps_nothing() -> None:
    store: CassetteStore = EmptyCassetteStore()
    recording = ChatRecording(
        text="Twelve days [1].",
        deltas=("Twelve ", "days [1]."),
        tool_calls=(),
        finish_reason="stop",
        usage=Usage(input_tokens=10, output_tokens=4),
        provider="fake",
        model="fake/extractive-v1",
        source=RecordSource.FAKE,
    )
    canonical = chat_request(request(), prompt_sha256=PROMPT_SHA256, messages=MESSAGES)

    store.put_chat(canonical, recording)
    store.put_vectors("fake/hash-384-v1", EmbedKind.QUERY, ["a"], [[1.0]], source=RecordSource.FAKE)
    store.put_scores("fake/lexical-v1", "q", ["p"], [0.5], source=RecordSource.FAKE)

    assert store.get_chat(canonical) is None
    assert store.get_vectors("fake/hash-384-v1", EmbedKind.QUERY, ["a", "b"]) == [None, None]
    assert store.get_scores("fake/lexical-v1", "q", ["p"]) == [None]


def test_a_chat_call_is_found_by_its_request_alone() -> None:
    canonical = chat_request(request(), prompt_sha256=PROMPT_SHA256, messages=MESSAGES)

    assert canonical == {
        "format": CASSETTE_FORMAT,
        "op": "chat",
        "purpose": "answer",
        "tier": "strong",
        "model": None,
        "prompt": {"id": "knowledge.answer", "version": 1, "sha256": PROMPT_SHA256},
        "messages": [{"role": "user", "content": "How many sick days a year?"}],
        "tools": [],
        "response_schema": None,
        "temperature": 0.0,
        "max_output_tokens": 1024,
    }


def test_the_digest_ignores_who_asks_when_and_on_which_budget() -> None:
    plain = request()
    busy = request(
        run_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        deadline=12.5,
        run_budget=RunBudget(),
    )
    eval_run = plain.model_copy(update={"budget_class": BudgetClass.EVAL})

    digests = {
        chat_request_sha256(item, prompt_sha256=PROMPT_SHA256, messages=MESSAGES)
        for item in (plain, busy, eval_run)
    }
    other_prompt = chat_request_sha256(plain, prompt_sha256="1" * 64, messages=MESSAGES)

    assert len(digests) == 1
    assert other_prompt not in digests


def test_the_digest_is_the_sha256_of_canonical_json() -> None:
    value = {"b": [1, "é"], "a": None}

    expected = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()

    assert canonical_sha256(value) == expected
    assert canonical_sha256({"a": None, "b": [1, "é"]}) == expected


def test_the_empty_store_misses_a_chat_call_with_nothing_to_compare() -> None:
    canonical = chat_request(request(), prompt_sha256=PROMPT_SHA256, messages=MESSAGES)

    miss = EmptyCassetteStore().chat_miss(canonical)

    assert miss.operation == "chat"
    assert miss.request_sha256 == canonical_sha256(canonical)
    assert "holds no recording" in miss.detail


def test_an_embedding_is_found_by_its_model_kind_and_exact_text() -> None:
    model = "@cf/baai/bge-small-en-v1.5:cls"
    canonical = embed_request(model, EmbedKind.QUERY, "Sick leave?")

    assert canonical == {
        "format": CASSETTE_FORMAT,
        "op": "embed",
        "model": model,
        "kind": "query",
        "text": "Sick leave?",
    }
    others = [
        embed_request(model, EmbedKind.DOCUMENT, "Sick leave?"),
        embed_request("@cf/baai/bge-small-en-v1.5:mean", EmbedKind.QUERY, "Sick leave?"),
        embed_request(model, EmbedKind.QUERY, "Sick leave? "),
    ]
    assert canonical_sha256(canonical) not in {canonical_sha256(other) for other in others}


def test_a_rerank_score_is_found_by_its_model_query_and_passage() -> None:
    canonical = rerank_request("@cf/baai/bge-reranker-base", "sick leave", "Twelve days.")

    assert canonical == {
        "format": CASSETTE_FORMAT,
        "op": "rerank",
        "model": "@cf/baai/bge-reranker-base",
        "query": "sick leave",
        "passage": "Twelve days.",
    }
    swapped = rerank_request("@cf/baai/bge-reranker-base", "Twelve days.", "sick leave")
    assert canonical_sha256(canonical) != canonical_sha256(swapped)


def test_a_text_digest_is_the_sha256_of_its_utf8_bytes() -> None:
    assert text_sha256("é") == hashlib.sha256("é".encode()).hexdigest()


def test_a_missed_embedding_names_its_digest_and_the_start_of_its_text() -> None:
    text = "Sick leave " + "x" * 200

    miss = embed_miss("fake/hash-384-v1", EmbedKind.DOCUMENT, text)

    assert miss.operation == "embed"
    assert miss.request_sha256 == canonical_sha256(
        embed_request("fake/hash-384-v1", EmbedKind.DOCUMENT, text)
    )
    assert repr(text[:MISS_TEXT_CHARACTERS]) in miss.detail
    assert text not in str(miss)
    assert "kind document" in miss.detail


def test_a_missed_rerank_score_names_its_digest_query_and_passage() -> None:
    miss = rerank_miss("fake/lexical-v1", "sick leave", "Twelve days.")

    assert miss.operation == "rerank"
    assert miss.request_sha256 == canonical_sha256(
        rerank_request("fake/lexical-v1", "sick leave", "Twelve days.")
    )
    assert "'sick leave'" in miss.detail
    assert "'Twelve days.'" in miss.detail
