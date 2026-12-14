"""Workers AI over HTTP, against `httpx.MockTransport`: requests, answers and every failure."""

import json
from collections.abc import Callable
from typing import Any, Final

import httpx
import pytest
from pydantic import SecretStr

from verve.ai.llm.errors import ModelOutputError
from verve.ai.llm.providers.base import (
    Closable,
    EmbedProvider,
    FailureKind,
    ProviderFailure,
    RerankProvider,
)
from verve.ai.llm.providers.workers_ai import (
    CONNECT_TIMEOUT_SECONDS,
    WorkersAiEmbedder,
    WorkersAiReranker,
)
from verve.ai.llm.registry import ModelSpec, load_registry

ACCOUNT: Final = "example-account-0001"
BASE_URL: Final = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/ai/run"
CREDENTIAL: Final = "dummy-credential-for-tests"
TIMEOUT: Final = 7.5

type Handler = Callable[[httpx.Request], httpx.Response]


def registry_model(model_id: str) -> ModelSpec:
    model = load_registry().model(model_id)
    assert model is not None
    return model


BGE: Final = registry_model("@cf/baai/bge-small-en-v1.5")
RERANKER: Final = registry_model("@cf/baai/bge-reranker-base")


def envelope(result: object, *, success: bool = True) -> dict[str, Any]:
    return {"success": success, "errors": [], "messages": [], "result": result}


def vectors_result(count: int, pooling: str = "cls") -> dict[str, Any]:
    data = [[float(row)] + [0.25] * 383 for row in range(count)]
    return {"shape": [count, 384], "data": data, "pooling": pooling}


class Recorder:
    """A transport handler that keeps every request and answers with a canned response."""

    def __init__(self, answer: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._answer = answer

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._answer(request)

    def body(self, number: int = 0) -> Any:
        return json.loads(self.requests[number].content)


def embedder(handler: Handler) -> WorkersAiEmbedder:
    return WorkersAiEmbedder(
        base_url=BASE_URL,
        api_token=SecretStr(CREDENTIAL),
        transport=httpx.MockTransport(handler),
    )


def reranker(handler: Handler) -> WorkersAiReranker:
    return WorkersAiReranker(
        base_url=BASE_URL,
        api_token=SecretStr(CREDENTIAL),
        transport=httpx.MockTransport(handler),
    )


async def test_an_embedding_call_posts_the_texts_with_cls_pooling() -> None:
    recorder = Recorder(lambda _: httpx.Response(200, json=envelope(vectors_result(2))))
    provider = embedder(recorder)

    answer = await provider.embed(BGE, ["first", "second"], timeout=TIMEOUT)
    await provider.aclose()

    (request,) = recorder.requests
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/@cf/baai/bge-small-en-v1.5"
    assert request.headers["authorization"] == f"Bearer {CREDENTIAL}"
    assert recorder.body() == {"text": ["first", "second"], "pooling": "cls"}
    assert request.extensions["timeout"] == {
        "connect": CONNECT_TIMEOUT_SECONDS,
        "read": TIMEOUT,
        "write": TIMEOUT,
        "pool": TIMEOUT,
    }
    assert [vector[:2] for vector in answer.vectors] == [[0.0, 0.25], [1.0, 0.25]]
    assert all(len(vector) == 384 for vector in answer.vectors)
    assert provider.name == "workers_ai"


def test_the_providers_are_embed_rerank_and_closable_providers() -> None:
    embed: EmbedProvider = embedder(lambda _: httpx.Response(500))
    rerank: RerankProvider = reranker(lambda _: httpx.Response(500))
    closable: list[Closable] = [
        embedder(lambda _: httpx.Response(500)),
        reranker(lambda _: httpx.Response(500)),
    ]

    assert (embed.name, rerank.name, len(closable)) == ("workers_ai", "workers_ai", 2)


async def test_vectors_of_another_pooling_are_refused() -> None:
    provider = embedder(lambda _: httpx.Response(200, json=envelope(vectors_result(1, "mean"))))

    with pytest.raises(ModelOutputError, match="pooled with 'mean'"):
        await provider.embed(BGE, ["first"], timeout=TIMEOUT)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([[0.5] * 384], "1 vectors for 2 texts"),
        ([[0.5] * 384, "not a vector"], "not numbers"),
        ([[0.5] * 384, [0.5, True]], "not numbers"),
    ],
)
async def test_vectors_that_do_not_answer_the_texts_are_refused(
    data: list[object], message: str
) -> None:
    result = {"shape": [len(data), 384], "data": data, "pooling": "cls"}
    provider = embedder(lambda _: httpx.Response(200, json=envelope(result)))

    with pytest.raises(ModelOutputError, match=message):
        await provider.embed(BGE, ["first", "second"], timeout=TIMEOUT)


async def test_a_rerank_call_scores_every_context_and_maps_scores_back_by_id() -> None:
    response = [{"id": 2, "score": -1.5}, {"id": 0, "score": 3.25}, {"id": 1, "score": 0.0}]
    recorder = Recorder(lambda _: httpx.Response(200, json=envelope({"response": response})))
    provider = reranker(recorder)

    answer = await provider.rerank(RERANKER, "sick leave", ["a", "b", "c"], timeout=TIMEOUT)

    assert str(recorder.requests[0].url) == f"{BASE_URL}/@cf/baai/bge-reranker-base"
    assert recorder.body() == {
        "query": "sick leave",
        "contexts": [{"text": "a"}, {"text": "b"}, {"text": "c"}],
    }
    assert answer.scores == [3.25, 0.0, -1.5]


@pytest.mark.parametrize(
    ("response", "message"),
    [
        ([{"id": 0, "score": 1.0}], "scored 1 of 2"),
        ([{"id": 0, "score": 1.0}, {"id": 0, "score": 2.0}], "twice"),
        ([{"id": 0, "score": 1.0}, {"id": 2, "score": 2.0}], "not sent: 2"),
        ([{"id": 0, "score": 1.0}, {"id": "1", "score": 2.0}], "not sent: '1'"),
        ([{"id": 0, "score": 1.0}, {"id": 1, "score": "high"}], "not a finite number"),
        ([{"id": 0, "score": 1.0}, ["id", 1]], "not an object"),
    ],
)
async def test_scores_that_do_not_answer_the_contexts_are_refused(
    response: list[object], message: str
) -> None:
    provider = reranker(lambda _: httpx.Response(200, json=envelope({"response": response})))

    with pytest.raises(ModelOutputError, match=message):
        await provider.rerank(RERANKER, "q", ["a", "b"], timeout=TIMEOUT)


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (500, FailureKind.SERVER_ERROR),
        (502, FailureKind.SERVER_ERROR),
        (503, FailureKind.SERVER_ERROR),
        (401, FailureKind.REFUSED),
        (403, FailureKind.REFUSED),
        (404, FailureKind.NOT_FOUND),
        (408, FailureKind.TIMEOUT),
        (400, FailureKind.INVALID_REQUEST),
        (413, FailureKind.INVALID_REQUEST),
        (422, FailureKind.INVALID_REQUEST),
    ],
)
async def test_an_http_error_maps_to_its_kind_of_failure(status: int, kind: FailureKind) -> None:
    error = {"success": False, "errors": [{"code": 7000, "message": "No route"}], "result": None}
    provider = embedder(lambda _: httpx.Response(status, json=error))

    with pytest.raises(ProviderFailure) as raised:
        await provider.embed(BGE, ["first"], timeout=TIMEOUT)

    assert (raised.value.kind, raised.value.status, raised.value.retry_after) == (
        kind,
        status,
        None,
    )


@pytest.mark.parametrize(("header", "seconds"), [("12", 12.0), ("0.5", 0.5), ("soon", None)])
async def test_a_429_is_rate_limited_with_its_retry_after(
    header: str, seconds: float | None
) -> None:
    provider = reranker(lambda _: httpx.Response(429, headers={"retry-after": header}))

    with pytest.raises(ProviderFailure) as raised:
        await provider.rerank(RERANKER, "q", ["a"], timeout=TIMEOUT)

    assert raised.value.kind is FailureKind.RATE_LIMITED
    assert raised.value.retry_after == seconds


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, content=b""),
        httpx.Response(200, content=b"<html>busy</html>"),
        httpx.Response(200, json=["not", "an", "envelope"]),
        httpx.Response(200, json=envelope(vectors_result(1), success=False)),
        httpx.Response(200, json=envelope(None)),
        httpx.Response(200, json=envelope({"shape": [0, 384], "data": [], "pooling": "cls"})),
        httpx.Response(200, json=envelope({"pooling": "cls"})),
    ],
)
async def test_a_200_without_a_usable_answer_is_empty(answer: httpx.Response) -> None:
    provider = embedder(lambda _: answer)

    with pytest.raises(ProviderFailure) as raised:
        await provider.embed(BGE, ["first"], timeout=TIMEOUT)

    assert raised.value.kind is FailureKind.EMPTY


async def test_a_rerank_answer_without_scores_is_empty() -> None:
    provider = reranker(lambda _: httpx.Response(200, json=envelope({"response": []})))

    with pytest.raises(ProviderFailure) as raised:
        await provider.rerank(RERANKER, "q", ["a"], timeout=TIMEOUT)

    assert raised.value.kind is FailureKind.EMPTY


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx.ReadTimeout("slow"), FailureKind.TIMEOUT),
        (httpx.ConnectTimeout("slow"), FailureKind.TIMEOUT),
        (httpx.ConnectError("refused"), FailureKind.CONNECTION),
        (httpx.RemoteProtocolError("closed"), FailureKind.CONNECTION),
    ],
)
async def test_timeouts_and_lost_connections_are_failures_of_their_kind(
    error: httpx.TransportError, kind: FailureKind
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        del request
        raise error

    with pytest.raises(ProviderFailure) as raised:
        await embedder(fail).embed(BGE, ["first"], timeout=TIMEOUT)

    assert raised.value.kind is kind
    assert raised.value.status is None


async def test_a_failure_names_neither_the_account_nor_the_credential() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    for provider_error in (
        embedder(lambda _: httpx.Response(500)),
        embedder(lambda _: httpx.Response(401)),
        embedder(fail),
    ):
        with pytest.raises(ProviderFailure) as raised:
            await provider_error.embed(BGE, ["first"], timeout=TIMEOUT)
        shown = str(raised.value)
        # No chained httpx error, whose message names the URL, rides along into a traceback.
        assert raised.value.__cause__ is None
        assert raised.value.__context__ is None or raised.value.__suppress_context__
        assert ACCOUNT not in shown
        assert CREDENTIAL not in shown
        assert "attempt failed" in shown
