"""The `POST /mcp` endpoint: one JSON-RPC message in, one JSON response out.

In order: the server must be enabled (`MCP_ENABLED`); the Host must be allowed (421 otherwise)
and the Origin absent or allowed (403); the body fits 1 MiB (the application's limit); the bearer
token is verified (401 with a challenge); the token's and person's rate limits hold (429); the
body is one JSON object (-32700, -32600); a modern request's `_meta` revision and its headers
agree (-32020, -32022); then the method is dispatched, and an activity row is written. The whole
request runs inside an `mcp.request` span. Responses are `application/json`; a notification gets
202 and no body.

A request whose `params._meta` names a revision is modern; one without is legacy, served by the
same handlers without a session and without elicitation (its writes wait in the inbox).
"""

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Any, Final

import structlog
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from verve.ai.tracing import forget_root, root_span
from verve.core import context as request_context
from verve.core.config import McpSettings
from verve.core.errors import AI_BUSY_RETRY_AFTER_SECONDS, AiBusy, RateLimited
from verve.core.ratelimit import UNKNOWN_IP, Limit
from verve.mcp import resources
from verve.mcp.activity import McpCallRecord, record_call, safe_target
from verve.mcp.auth import (
    UNAUTHENTICATED_CODE,
    UNAUTHENTICATED_MESSAGE,
    authenticate,
    www_authenticate,
)
from verve.mcp.context import deps_from_state
from verve.mcp.errors import McpError, UnknownTool
from verve.mcp.protocol import (
    HEADER_METHOD,
    HEADER_MISMATCH,
    HEADER_NAME,
    HEADER_PROTOCOL_VERSION,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    LEGACY,
    META,
    META_PROTOCOL_VERSION,
    METHOD_NOT_FOUND,
    MODERN,
    NAMED_METHODS,
    PARSE_ERROR,
    RATE_LIMITED,
    UNSUPPORTED_PROTOCOL_VERSION,
    ClientCapabilities,
    InitializeParams,
    JsonRpcNotification,
    JsonRpcRequest,
    JsonRpcResultResponse,
    Method,
    RateLimitedData,
    RequestId,
    RequestMeta,
    UnsupportedVersionData,
    decode_header_value,
)
from verve.mcp.schemas import McpCallMethod, McpCallStatus, McpDeps, McpRequest, McpResult
from verve.mcp.server import SUPPORTED_VERSIONS, handler_for, negotiated
from verve.modules.identity.access_tokens import VerifiedToken, touch_token

DISABLED_MESSAGE: Final = "The MCP server is turned off."
HOST_MESSAGE: Final = "This server does not answer for that host."
ORIGIN_MESSAGE: Final = "Requests from this origin are not allowed."
BODY_MAX: Final = 1024 * 1024
BODY_MESSAGE: Final = "The request body is larger than 1 MiB."
PARSE_MESSAGE: Final = "Parse error"
BATCH_MESSAGE: Final = "Batches are not supported: send one JSON-RPC message per request."
INVALID_MESSAGE: Final = "Invalid request"
META_MESSAGE: Final = (
    "params._meta needs io.modelcontextprotocol/protocolVersion and "
    "io.modelcontextprotocol/clientCapabilities."
)
VERSION_MESSAGE: Final = "Unsupported protocol version"
HEADER_MESSAGE: Final = "The {header} header does not match the request body."
RATE_MESSAGE: Final = "Rate limited: retry after {seconds} seconds"
AI_BUSY_MESSAGE: Final = "The assistant is busy: retry after {seconds} seconds"
INTERNAL_MESSAGE: Final = "Internal error"
# The rate limits: per token, per token and day, per person, and per address that fails.
TOKEN_LIMIT: Final = 60
TOKEN_DAY_LIMIT: Final = 1000
USER_LIMIT: Final = 120
UNAUTHENTICATED_LIMIT: Final = 20
MINUTE: Final = timedelta(minutes=1)
DAY: Final = timedelta(days=1)
UNKNOWN_PROTOCOL: Final = "unknown"
PROTOCOL_MAX: Final = 20
UNAUTHENTICATED: Final = "unauthenticated"

log = structlog.get_logger(__name__)


@dataclass(slots=True)
class _Exchange:
    """What one request learned on its way, for its activity row, its log line and its span."""

    request_id: str
    client_ip: str | None
    started: float
    at: datetime
    verified: VerifiedToken | None = None
    call_id: uuid.UUID | None = None
    method: McpCallMethod = McpCallMethod.OTHER
    target: str | None = None
    protocol: str = UNKNOWN_PROTOCOL
    client_name: str | None = None
    status: McpCallStatus | str = McpCallStatus.OK
    error_code: str | None = None
    action_id: uuid.UUID | None = None
    guard_flagged: bool = False
    notification: bool = False

    @property
    def latency_ms(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)


@dataclass(frozen=True, slots=True)
class _Admitted:
    """A request past its checks: its token, and the id of its activity row."""

    verified: VerifiedToken
    call_id: uuid.UUID


async def handle(request: Request) -> Response:
    """Answer one MCP request.

    Args:
        request: The HTTP request.

    Returns:
        The JSON-RPC response, or 202 with no body for a notification.
    """
    settings: McpSettings = request.app.state.settings
    if not settings.mcp_enabled:
        return error_response(
            McpError(METHOD_NOT_FOUND, DISABLED_MESSAGE, status=HTTPStatus.NOT_FOUND), None
        )
    request_id = request_context.request_id_of(request) or ""
    exchange = _Exchange(
        request_id=request_id,
        client_ip=request_context.trusted_client_ip(request),
        started=time.perf_counter(),
        at=request.app.state.clock.now(),
    )
    # Minted before the span, so every request, refused ones included, has its own trace; the
    # id becomes the activity row's once the token is verified.
    call_id: uuid.UUID = request.app.state.ids.new()
    with root_span(
        "mcp.request", trace_id=call_id, **{"verve.request_id": request_id}
    ) as handle_span:
        response = await _answer(request, settings, exchange, call_id)
        if exchange.call_id is None:
            # Refused before its token held: the trace stays in the files, out of Langfuse.
            forget_root(call_id)
        if exchange.verified is not None and not exchange.notification:
            await _record(request, exchange)
        _log(exchange, response.status_code)
        handle_span.set(
            **{
                "verve.mcp.method": exchange.method.value,
                "verve.mcp.protocol": (
                    exchange.protocol
                    if exchange.protocol in SUPPORTED_VERSIONS
                    else UNKNOWN_PROTOCOL
                ),
                "verve.status": str(exchange.status),
                "verve.latency_ms": exchange.latency_ms,
            }
        )
        if exchange.call_id is not None:
            handle_span.set(**{"verve.mcp_call_id": str(exchange.call_id)})
    return response


def error_response(error: McpError, request_id: RequestId | None) -> JSONResponse:
    """Return a JSON-RPC error as the HTTP response the transport sends."""
    return JSONResponse(
        error.response(request_id).wire(), status_code=error.status, headers=error.headers
    )


def request_id_of(body: bytes) -> RequestId | None:
    """Return a request's id when the body is a JSON object with a string or integer id."""
    message = _loads(body)
    if not isinstance(message, dict):
        return None
    return _id_of(message)


async def _answer(  # noqa: PLR0911 - one return per way a request can end
    request: Request, settings: McpSettings, exchange: _Exchange, call_id: uuid.UUID
) -> Response:
    """Run the checks in order, then the method; every refusal is a JSON-RPC error."""
    try:
        deps, admitted, message = await _admit(request, settings, exchange, call_id)
    except McpError as refused:
        return error_response(refused, None)
    except Exception:
        # The database or Redis failing while the token is checked is still answered in JSON-RPC.
        log.exception("mcp_request_failed", method=exchange.method.value)
        return _internal_error(exchange, None)
    request_id: RequestId | None = None
    try:
        rpc = _request(message, exchange)
        if rpc is None:
            return Response(status_code=HTTPStatus.ACCEPTED)
        request_id = rpc.id
        call = _verified_request(request, rpc, exchange, admitted)
        return await _dispatch(deps, rpc, call, exchange)
    except AiBusy:
        # Every place for a model-backed request is taken: the client retries, as after a limit.
        exchange.status = McpCallStatus.RATE_LIMITED
        exchange.error_code = str(RATE_LIMITED)
        return error_response(_ai_busy(), request_id)
    except McpError as error:
        denied = isinstance(error, UnknownTool)
        exchange.status = McpCallStatus.DENIED if denied else McpCallStatus.ERROR
        exchange.error_code = str(error.code)
        return error_response(error, request_id)
    except Exception:
        log.exception("mcp_request_failed", method=exchange.method.value)
        return _internal_error(exchange, request_id)


def _internal_error(exchange: _Exchange, request_id: RequestId | None) -> JSONResponse:
    """Answer an unexpected failure, logged already, as a JSON-RPC internal error (500)."""
    exchange.status = McpCallStatus.ERROR
    exchange.error_code = str(INTERNAL_ERROR)
    failure = McpError(INTERNAL_ERROR, INTERNAL_MESSAGE, status=HTTPStatus.INTERNAL_SERVER_ERROR)
    return error_response(failure, request_id)


async def _admit(
    request: Request, settings: McpSettings, exchange: _Exchange, call_id: uuid.UUID
) -> tuple[McpDeps, _Admitted, Any]:
    """Check the address, the body's size, the token and the limits; return the body as JSON.

    `call_id`, the request's trace id, becomes its activity row's id once the token is verified.

    Raises:
        McpError: 421 or 403 for the address, 413 for the body, 401 for the token, 429 past a
            limit.
    """
    refused = _refused_by_address(request, settings)
    if refused is not None:
        exchange.status = UNAUTHENTICATED
        raise refused
    body = await request.body()
    if len(body) > BODY_MAX:
        exchange.status = UNAUTHENTICATED
        raise McpError(INVALID_REQUEST, BODY_MESSAGE, status=HTTPStatus.CONTENT_TOO_LARGE)
    state = request.app.state
    message = _loads(body)
    _peek(exchange, message, request)
    try:
        # An address that has used up its failed verifications is refused before any lookup.
        await state.rate_limiter.check_used_up(_unauthenticated_limit(exchange))
    except RateLimited as limited:
        exchange.status = UNAUTHENTICATED
        raise _rate_limited(limited.retry_after) from None
    verified = await authenticate(
        state.sessions, request.headers.get("authorization"), clock=state.clock
    )
    if verified is None:
        exchange.status = UNAUTHENTICATED
        raise await _unauthenticated(state, settings, exchange)
    deps = deps_from_state(state)
    admitted = _Admitted(verified=verified, call_id=call_id)
    exchange.verified = verified
    exchange.call_id = admitted.call_id
    try:
        await _count(deps, verified)
    except RateLimited as limited:
        exchange.status = McpCallStatus.RATE_LIMITED
        exchange.error_code = str(RATE_LIMITED)
        raise _rate_limited(limited.retry_after) from None
    await touch_token(deps.sessions, verified.token_id, deps.clock.now())
    return deps, admitted, message


def _refused_by_address(request: Request, settings: McpSettings) -> McpError | None:
    """Refuse a Host the server does not answer for (421) and an Origin not allowed (403)."""
    host = request.headers.get("host", "").lower()
    if host not in settings.mcp_allowed_hosts:
        return McpError(INVALID_REQUEST, HOST_MESSAGE, status=HTTPStatus.MISDIRECTED_REQUEST)
    origin = request.headers.get("origin")
    if origin is not None and origin.lower() not in settings.mcp_allowed_origins:
        return McpError(INVALID_REQUEST, ORIGIN_MESSAGE, status=HTTPStatus.FORBIDDEN)
    return None


async def _unauthenticated(state: Any, settings: McpSettings, exchange: _Exchange) -> McpError:
    """Count a failed verification against the address's limit; 401 with a challenge, or 429."""
    try:
        await state.rate_limiter.check(_unauthenticated_limit(exchange))
    except RateLimited as limited:
        return _rate_limited(limited.retry_after)
    return McpError(
        UNAUTHENTICATED_CODE,
        UNAUTHENTICATED_MESSAGE,
        status=HTTPStatus.UNAUTHORIZED,
        headers={"WWW-Authenticate": www_authenticate(settings)},
    )


def _unauthenticated_limit(exchange: _Exchange) -> Limit:
    """The limit on an address's failed verifications: 20 a minute."""
    return Limit("mcp:unauth", exchange.client_ip or UNKNOWN_IP, UNAUTHENTICATED_LIMIT, MINUTE)


async def _count(deps: McpDeps, verified: VerifiedToken) -> None:
    """Count the request against the token's and the person's limits."""
    await deps.rate_limiter.check(
        Limit("mcp:token", str(verified.token_id), TOKEN_LIMIT, MINUTE),
        Limit("mcp:token:day", str(verified.token_id), TOKEN_DAY_LIMIT, DAY),
        Limit("mcp:user", str(verified.user_id), USER_LIMIT, MINUTE),
    )


def _ai_busy() -> McpError:
    """The answer while the AI bulkhead is full: 503, retry after a few seconds."""
    return McpError(
        RATE_LIMITED,
        AI_BUSY_MESSAGE.format(seconds=AI_BUSY_RETRY_AFTER_SECONDS),
        status=HTTPStatus.SERVICE_UNAVAILABLE,
        data=RateLimitedData(retry_after=AI_BUSY_RETRY_AFTER_SECONDS).wire(),
        headers={"Retry-After": str(AI_BUSY_RETRY_AFTER_SECONDS)},
    )


def _rate_limited(retry_after: int) -> McpError:
    return McpError(
        RATE_LIMITED,
        RATE_MESSAGE.format(seconds=retry_after),
        status=HTTPStatus.TOO_MANY_REQUESTS,
        data=RateLimitedData(retry_after=retry_after).wire(),
        headers={"Retry-After": str(retry_after)},
    )


def _request(message: Any, exchange: _Exchange) -> JsonRpcRequest | None:
    """Return the request the body holds; `None` for a notification, which needs no answer.

    Raises:
        McpError: -32700 for a body that is not JSON, -32600 for a batch or anything else that
            is not one JSON-RPC request or notification.
    """
    if message is _UNREADABLE:
        raise McpError(PARSE_ERROR, PARSE_MESSAGE)
    if isinstance(message, list):
        raise McpError(INVALID_REQUEST, BATCH_MESSAGE)
    if not isinstance(message, dict):
        raise McpError(INVALID_REQUEST, INVALID_MESSAGE)
    try:
        if "id" not in message:
            JsonRpcNotification.model_validate(message)
            exchange.notification = True
            return None
        return JsonRpcRequest.model_validate(message)
    except ValidationError:
        raise McpError(INVALID_REQUEST, INVALID_MESSAGE) from None


def _verified_request(
    request: Request, rpc: JsonRpcRequest, exchange: _Exchange, admitted: _Admitted
) -> McpRequest:
    """Check the request's revision and its headers; return it as its handler gets it.

    Raises:
        McpError: -32022 for a revision the server does not speak, -32602 for a modern request
            without its `_meta`, -32020 for a header that does not match the body.
    """
    headers = request.headers
    meta = rpc.params.get(META)
    meta_version = meta.get(META_PROTOCOL_VERSION) if isinstance(meta, dict) else None
    header_version = headers.get(HEADER_PROTOCOL_VERSION)
    capabilities = ClientCapabilities()
    if meta_version is not None:
        if not isinstance(meta_version, str):
            raise McpError(INVALID_PARAMS, META_MESSAGE)
        exchange.protocol = meta_version[:PROTOCOL_MAX]
        if meta_version not in SUPPORTED_VERSIONS:
            raise _unsupported(meta_version)
        try:
            parsed_meta = RequestMeta.model_validate(meta)
        except ValidationError:
            raise McpError(INVALID_PARAMS, META_MESSAGE) from None
        if parsed_meta.client_info is not None:
            exchange.client_name = parsed_meta.client_info.name
        if meta_version == MODERN:
            _check_headers(request, rpc, meta_version)
            capabilities = parsed_meta.client_capabilities
        elif header_version is not None and header_version != meta_version:
            raise McpError(HEADER_MISMATCH, HEADER_MESSAGE.format(header=HEADER_PROTOCOL_VERSION))
    elif header_version == MODERN:
        exchange.protocol = MODERN
        raise McpError(INVALID_PARAMS, META_MESSAGE)
    elif header_version is not None and header_version not in LEGACY:
        exchange.protocol = header_version[:PROTOCOL_MAX]
        raise _unsupported(header_version)
    else:
        revision, client_name = _legacy_opening(rpc)
        exchange.protocol = header_version or revision
        exchange.client_name = client_name
    return McpRequest(
        verified=admitted.verified,
        call_id=admitted.call_id,
        request_id=exchange.request_id,
        client_ip=exchange.client_ip,
        protocol_version=exchange.protocol,
        params=rpc.params,
        capabilities=capabilities,
    )


def _legacy_opening(rpc: JsonRpcRequest) -> tuple[str, str | None]:
    """Return a legacy request's revision and client: those `initialize` names, else the latest."""
    if rpc.method != Method.INITIALIZE:
        return LEGACY[0], None
    try:
        params = InitializeParams.model_validate(rpc.params)
    except ValidationError:
        return LEGACY[0], None
    client = params.client_info.name if params.client_info is not None else None
    return negotiated(params.protocol_version), client


def _check_headers(request: Request, rpc: JsonRpcRequest, version: str) -> None:
    """Check that a modern request's headers mirror its body.

    Raises:
        McpError: -32020 naming the first header that is missing or differs.
    """
    headers = request.headers
    if headers.get(HEADER_PROTOCOL_VERSION) != version:
        raise McpError(HEADER_MISMATCH, HEADER_MESSAGE.format(header=HEADER_PROTOCOL_VERSION))
    if headers.get(HEADER_METHOD) != rpc.method:
        raise McpError(HEADER_MISMATCH, HEADER_MESSAGE.format(header=HEADER_METHOD))
    if rpc.method in NAMED_METHODS:
        named = rpc.params.get("uri" if rpc.method == Method.RESOURCES_READ else "name")
        sent = headers.get(HEADER_NAME)
        decoded = None if sent is None else decode_header_value(sent)
        if not isinstance(named, str) or decoded != named:
            raise McpError(HEADER_MISMATCH, HEADER_MESSAGE.format(header=HEADER_NAME))


def _unsupported(requested: str) -> McpError:
    return McpError(
        UNSUPPORTED_PROTOCOL_VERSION,
        VERSION_MESSAGE,
        data=UnsupportedVersionData(supported=list(SUPPORTED_VERSIONS), requested=requested).wire(),
    )


async def _dispatch(
    deps: McpDeps, rpc: JsonRpcRequest, call: McpRequest, exchange: _Exchange
) -> Response:
    """Run the method's handler and answer with its result."""
    handler = handler_for(rpc.method)
    outcome = await handler(deps, call)
    if isinstance(outcome, McpResult):
        exchange.status = outcome.status
        exchange.error_code = outcome.error_code
        exchange.action_id = outcome.action_id
        exchange.guard_flagged = outcome.guard_flagged
        result = outcome.result.wire()
    else:
        result = outcome.wire()
    return JSONResponse(JsonRpcResultResponse(id=rpc.id, result=result).wire())


def _peek(exchange: _Exchange, message: Any, request: Request) -> None:
    """Note the method and target the body names, before it is checked, for the activity row."""
    if not isinstance(message, dict):
        return
    method = message.get("method")
    params = message.get("params")
    if not isinstance(method, str):
        return
    try:
        exchange.method = McpCallMethod(method)
    except ValueError:
        return
    if not isinstance(params, dict):
        return
    if exchange.method in {McpCallMethod.TOOLS_CALL, McpCallMethod.PROMPTS_GET}:
        name = params.get("name")
        exchange.target = name if isinstance(name, str) else None
    elif exchange.method is McpCallMethod.RESOURCES_READ:
        uri = params.get("uri")
        exchange.target = resources.target_of(uri) if isinstance(uri, str) else None
    header_version = request.headers.get(HEADER_PROTOCOL_VERSION)
    if header_version is not None:
        exchange.protocol = header_version[:PROTOCOL_MAX]


async def _record(request: Request, exchange: _Exchange) -> None:
    """Write the call's activity row; a failure to write it is logged, never the client's."""
    verified = exchange.verified
    if verified is None or exchange.call_id is None:
        return
    status = exchange.status
    record = McpCallRecord(
        id=exchange.call_id,
        at=exchange.at,
        token_id=verified.token_id,
        user_id=verified.user_id,
        request_id=exchange.request_id,
        method=exchange.method,
        target=exchange.target,
        status=status if isinstance(status, McpCallStatus) else McpCallStatus.ERROR,
        error_code=exchange.error_code,
        action_id=exchange.action_id,
        latency_ms=exchange.latency_ms,
        protocol_version=exchange.protocol,
        client_name=exchange.client_name,
        guard_flagged=exchange.guard_flagged,
    )
    try:
        await record_call(request.app.state.sessions, record)
    except Exception as error:  # noqa: BLE001 - the answer stands without its log row
        log.warning("mcp_activity_not_recorded", error=type(error).__name__)


def _log(exchange: _Exchange, http_status: int) -> None:
    """Write the request's one log line: never its arguments, its result or its token."""
    verified = exchange.verified
    log.info(
        "mcp.request",
        method=exchange.method.value,
        target=safe_target(exchange.target),
        status=str(exchange.status),
        http_status=http_status,
        latency_ms=exchange.latency_ms,
        protocol=exchange.protocol,
        client=exchange.client_name,
        token_id=None if verified is None else str(verified.token_id),
    )


class _Unreadable:
    """The body was not JSON."""


_UNREADABLE: Final = _Unreadable()


def _loads(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        # Nesting deeper than the interpreter's stack is not JSON the server reads either.
        return _UNREADABLE


def _id_of(message: dict[str, Any]) -> RequestId | None:
    request_id = message.get("id")
    if isinstance(request_id, str) or (
        isinstance(request_id, int) and not isinstance(request_id, bool)
    ):
        return request_id
    return None
