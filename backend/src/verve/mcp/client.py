"""A small MCP client for tests, evals and the memory probe; it speaks revision 2026-07-28.

It talks to an application in-process (over ASGI) or to a running server by URL, sending the
token, `_meta` and the mirrored headers on every request. `call_tool(..., answer=...)` answers an
input request through `answer` and retries, as an editor's confirmation form would.
"""

import base64
import itertools
from collections.abc import Callable, Mapping
from types import TracebackType
from typing import Any, Final, Self
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI

from verve import __version__
from verve.mcp.protocol import (
    BASE64_PREFIX,
    BASE64_SUFFIX,
    HEADER_METHOD,
    HEADER_NAME,
    HEADER_PROTOCOL_VERSION,
    META,
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_PROTOCOL_VERSION,
    MODERN,
    CallToolResult,
    DiscoverResult,
    ElicitRequest,
    ElicitResult,
    GetPromptResult,
    InputRequiredResult,
    ListToolsResult,
    Method,
    ReadResourceResult,
    ResultType,
)

type Answer = Callable[[ElicitRequest], ElicitResult]
"""Turns a confirmation form into the person's answer."""

CLIENT_NAME: Final = "verve-mcp-client"
MCP_PATH: Final = "/mcp"
ACCEPT: Final = "application/json, text/event-stream"
# The most rounds of input a call answers before it returns the request it was left with.
MAX_ROUNDS: Final = 3
TIMEOUT_SECONDS: Final = 30.0
# The characters a header value may hold as they are; anything else is sent base64-encoded.
SAFE_HEADER: Final = frozenset(chr(code) for code in range(0x20, 0x7F))


class McpClientError(Exception):
    """A JSON-RPC error the server answered with.

    Attributes:
        code: The JSON-RPC code.
        message: The error's message.
        data: Its details, if any.
        status: The HTTP status it came with.
    """

    def __init__(self, code: int, message: str, data: Any, status: int) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.data = data
        self.status = status


def request_meta(*, elicitation: bool) -> dict[str, Any]:
    """Return the `_meta` a modern request carries: the revision, the capabilities, the client."""
    capabilities: dict[str, Any] = {"elicitation": {"form": {}}} if elicitation else {}
    return {
        META_PROTOCOL_VERSION: MODERN,
        META_CLIENT_CAPABILITIES: capabilities,
        META_CLIENT_INFO: {"name": CLIENT_NAME, "version": __version__},
    }


def header_value(text: str) -> str:
    """Return a header value for `text`: as it is when safe ASCII, else `=?base64?…?=`."""
    if all(character in SAFE_HEADER for character in text):
        return text
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return f"{BASE64_PREFIX}{encoded}{BASE64_SUFFIX}"


class McpClient:
    """An MCP client bound to one token.

    Attributes:
        target: The application (in-process) or the server's MCP URL.
        elicitation: Whether requests declare form elicitation.
    """

    def __init__(self, app_or_url: FastAPI | str, token: str, *, elicitation: bool) -> None:
        """Create the client.

        Args:
            app_or_url: The application, reached in-process, or the server's MCP URL.
            token: The personal access token, sent as a bearer token and never logged.
            elicitation: Whether requests declare form elicitation in their capabilities.
        """
        self.target = app_or_url
        self.elicitation = elicitation
        self._bearer = token
        self._ids = itertools.count(1)
        if isinstance(app_or_url, str):
            self._url = app_or_url
            self._http = httpx.AsyncClient(timeout=TIMEOUT_SECONDS)
        else:
            # The public API address's host is always one the server answers for.
            public = urlsplit(app_or_url.state.settings.public_api_url)
            base = f"{public.scheme}://{public.netloc}"
            self._url = f"{base}{MCP_PATH}"
            self._http = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_or_url),
                base_url=base,
                timeout=TIMEOUT_SECONDS,
            )

    async def __aenter__(self) -> Self:
        """Return the client, ready for use."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the client."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the client's connections."""
        await self._http.aclose()

    async def discover(self) -> DiscoverResult:
        """Send `server/discover`."""
        return DiscoverResult.model_validate(await self.request(Method.DISCOVER, {}))

    async def list_tools(self) -> ListToolsResult:
        """Send `tools/list`."""
        return ListToolsResult.model_validate(await self.request(Method.TOOLS_LIST, {}))

    async def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any],
        *,
        answer: Answer | None = None,
    ) -> CallToolResult | InputRequiredResult:
        """Send `tools/call`; with `answer`, answer input requests and retry (three rounds).

        Args:
            name: The tool.
            arguments: Its arguments.
            answer: Turns each confirmation form into the person's answer; without it an
                input-required result is returned as it is.

        Returns:
            The tool's result, or the input-required result left unanswered.
        """
        params: dict[str, Any] = {"name": name, "arguments": dict(arguments)}
        result = _tool_result(await self.request(Method.TOOLS_CALL, params))
        for _ in range(MAX_ROUNDS):
            if answer is None or not isinstance(result, InputRequiredResult):
                break
            retry = dict(params)
            if result.input_requests:
                retry["inputResponses"] = {
                    key: answer(asked).wire() for key, asked in result.input_requests.items()
                }
            if result.request_state is not None:
                retry["requestState"] = result.request_state
            result = _tool_result(await self.request(Method.TOOLS_CALL, retry))
        return result

    async def read_resource(self, uri: str) -> ReadResourceResult:
        """Send `resources/read`."""
        return ReadResourceResult.model_validate(
            await self.request(Method.RESOURCES_READ, {"uri": uri})
        )

    async def get_prompt(
        self,
        name: str,
        arguments: Mapping[str, str] | None = None,
    ) -> GetPromptResult:
        """Send `prompts/get`."""
        params = {"name": name, "arguments": dict(arguments or {})}
        return GetPromptResult.model_validate(await self.request(Method.PROMPTS_GET, params))

    async def request(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        """Send a modern request with its `_meta` and headers; return its result.

        Raises:
            McpClientError: If the server answers with a JSON-RPC error.
        """
        body = dict(params)
        body[META] = request_meta(elicitation=self.elicitation)
        headers = {HEADER_PROTOCOL_VERSION: MODERN, HEADER_METHOD: method}
        named = body.get("uri" if method == Method.RESOURCES_READ else "name")
        if isinstance(named, str):
            headers[HEADER_NAME] = header_value(named)
        response = await self.raw(method, body, headers)
        message = response.json()
        error = message.get("error")
        if error is not None:
            raise McpClientError(
                error.get("code"), error.get("message", ""), error.get("data"), response.status_code
            )
        result: dict[str, Any] = message["result"]
        return result

    async def raw(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send any request as given, for tests of the transport's refusals.

        Only the token and the content type are added: no `_meta` and no mirrored headers.
        """
        message = {
            "jsonrpc": "2.0",
            "id": next(self._ids),
            "method": method,
            "params": dict(params or {}),
        }
        return await self._http.post(self._url, json=message, headers=self._headers(headers))

    async def post(
        self, content: bytes, headers: Mapping[str, str] | None = None
    ) -> httpx.Response:
        """Send a body as it is (not JSON, a batch, too large), with the token."""
        return await self._http.post(self._url, content=content, headers=self._headers(headers))

    def _headers(self, extra: Mapping[str, str] | None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._bearer}",
            "Content-Type": "application/json",
            "Accept": ACCEPT,
            **(extra or {}),
        }


def _tool_result(result: dict[str, Any]) -> CallToolResult | InputRequiredResult:
    if result.get("resultType") == ResultType.INPUT_REQUIRED:
        return InputRequiredResult.model_validate(result)
    return CallToolResult.model_validate(result)
