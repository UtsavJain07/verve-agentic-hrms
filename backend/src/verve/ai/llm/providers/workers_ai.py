"""Cloudflare Workers AI: the embedding model and the reranker, over HTTP.

- `WorkersAiEmbedder` posts `{"text": [...], "pooling": "cls"}` to `{base_url}/<model id>` and
  reads `result: {shape: [n, 384], data: [[...], ...], pooling}`.
- `WorkersAiReranker` posts `{"query": q, "contexts": [{"text": p}, ...]}` without `top_k`, so every
  context is scored, and reads `result: {response: [{id, score}, ...]}`, mapped back by `id` (the
  context's index).

Every answer comes in Cloudflare's envelope (`success`, `errors`, `result`). A failed attempt
raises one `ProviderFailure` whose kind tells the gateway what to do, as for every provider
(`failure_for_status`): a 429 is rate limited (with its `retry-after`), a 5xx a server error, a
timeout and a lost connection their own kinds, a 200 without a usable answer empty, a 401 or 403
refused, a 404 not found, and another 4xx an invalid request.
Answers that arrive but contradict the request (a vector of another pooling, a score for a context
that was not sent) raise `ModelOutputError`. Providers never retry: the gateway does.

The base URL holds the account id and the token authorises every call, so neither appears in an
error message; the token is sent only in the `Authorization` header.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

import httpx
from pydantic import SecretStr

from verve.ai.llm.errors import ModelOutputError
from verve.ai.llm.providers.base import (
    FailureKind,
    ProviderFailure,
    ProviderScores,
    ProviderVectors,
    failure_for_status,
    rate_limit_headers,
)
from verve.ai.llm.registry import ModelSpec

PROVIDER_NAME: Final = "workers_ai"
CONNECT_TIMEOUT_SECONDS: Final = 5.0
DEFAULT_POOLING: Final = "cls"
SUCCESS: Final = range(200, 300)


class _WorkersAiClient:
    """The HTTP client both models share the shape of: one `httpx.AsyncClient` per provider.

    Args:
        base_url: `https://api.cloudflare.com/client/v4/accounts/<account id>/ai/run`.
        api_token: A token limited to Workers AI.
        transport: The transport; the network's when omitted (tests pass a `MockTransport`).
    """

    name: str = PROVIDER_NAME

    def __init__(
        self,
        *,
        base_url: str,
        api_token: SecretStr,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_token.get_secret_value()}"},
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    async def _run(
        self,
        model: ModelSpec,
        body: Mapping[str, Any],
        *,
        timeout: float,  # noqa: ASYNC109 - applied to the HTTP call
    ) -> dict[str, Any]:
        """Post one call to a model and return its `result`.

        Raises:
            ProviderFailure: If the call failed or brought no usable answer.
        """
        try:
            response = await self._client.post(
                model.id,
                json=body,
                timeout=httpx.Timeout(timeout, connect=CONNECT_TIMEOUT_SECONDS),
            )
        except httpx.TimeoutException:
            # httpx's own error names the URL, which holds the account id: it is not chained.
            raise ProviderFailure(FailureKind.TIMEOUT) from None
        except httpx.TransportError:
            raise ProviderFailure(FailureKind.CONNECTION) from None
        status = response.status_code
        if status not in SUCCESS:
            raise failure_for_status(status, headers=rate_limit_headers(response.headers))
        try:
            envelope = response.json()
        except ValueError:
            raise ProviderFailure(FailureKind.EMPTY, status=status) from None
        if not isinstance(envelope, dict) or envelope.get("success") is not True:
            raise ProviderFailure(FailureKind.EMPTY, status=status)
        result = envelope.get("result")
        if not isinstance(result, dict):
            raise ProviderFailure(FailureKind.EMPTY, status=status)
        return result


class WorkersAiEmbedder(_WorkersAiClient):
    """The embedding model on Workers AI (`@cf/baai/bge-small-en-v1.5`, `cls` pooling)."""

    async def embed(
        self,
        model: ModelSpec,
        texts: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - applied to the HTTP call
    ) -> ProviderVectors:
        """Return one vector per text, in their order.

        Raises:
            ProviderFailure: If the call failed or brought no vectors.
            ModelOutputError: If the vectors are of another pooling, or not one per text.
        """
        pooling = model.pooling or DEFAULT_POOLING
        result = await self._run(model, {"text": list(texts), "pooling": pooling}, timeout=timeout)
        data = result.get("data")
        if not isinstance(data, list) or not data:
            raise ProviderFailure(FailureKind.EMPTY, status=200)
        if result.get("pooling", pooling) != pooling:
            raise ModelOutputError(f"The embedding model pooled with {result.get('pooling')!r}.")
        if len(data) != len(texts):
            raise ModelOutputError(
                f"The embedding model answered {len(data)} vectors for {len(texts)} texts."
            )
        return ProviderVectors(vectors=[_vector(row) for row in data])


class WorkersAiReranker(_WorkersAiClient):
    """The reranker on Workers AI (`@cf/baai/bge-reranker-base`)."""

    async def rerank(
        self,
        model: ModelSpec,
        query: str,
        passages: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - applied to the HTTP call
    ) -> ProviderScores:
        """Return each passage's raw score, in their order.

        Raises:
            ProviderFailure: If the call failed or brought no scores.
            ModelOutputError: If the scores are not one for each context sent.
        """
        body = {"query": query, "contexts": [{"text": passage} for passage in passages]}
        result = await self._run(model, body, timeout=timeout)
        response = result.get("response")
        if not isinstance(response, list) or not response:
            raise ProviderFailure(FailureKind.EMPTY, status=200)
        scores: dict[int, float] = {}
        for item in response:
            index, score = _scored_context(item, len(passages))
            if index in scores:
                raise ModelOutputError(f"The reranker scored context {index} twice.")
            scores[index] = score
        if len(scores) != len(passages):
            raise ModelOutputError(
                f"The reranker scored {len(scores)} of {len(passages)} contexts."
            )
        return ProviderScores(scores=[scores[index] for index in range(len(passages))])


def _vector(row: object) -> list[float]:
    """Return one vector of the answer, refusing one that is not a list of finite numbers."""
    if not isinstance(row, list) or not all(_is_number(value) for value in row):
        raise ModelOutputError("The embedding model answered a vector that is not numbers.")
    return [float(value) for value in row]


def _scored_context(item: object, contexts: int) -> tuple[int, float]:
    """Return the index and raw score of one scored context."""
    if not isinstance(item, dict):
        raise ModelOutputError("The reranker answered a score that is not an object.")
    index, score = item.get("id"), item.get("score")
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < contexts:
        raise ModelOutputError(f"The reranker scored a context that was not sent: {index!r}.")
    if not isinstance(score, int | float) or not _is_number(score):
        raise ModelOutputError("The reranker answered a score that is not a finite number.")
    return index, float(score)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
