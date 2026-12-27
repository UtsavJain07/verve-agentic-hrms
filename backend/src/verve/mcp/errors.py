"""The MCP endpoint's errors: JSON-RPC error objects, never RFC 9457 problems.

An `McpError` carries the JSON-RPC code and message, the HTTP status the transport sends it with,
optional details and headers (`Retry-After`, `WWW-Authenticate`). `InvalidParams` is -32602;
`UnknownTool` is the one a token gets for a tool it may not see, which the activity log records
as `denied`.
"""

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final

from verve.mcp.protocol import (
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    JsonRpcError,
    JsonRpcErrorResponse,
    RequestId,
)

# The most of a client's own text an error message repeats.
NAME_ECHOED: Final = 120


class McpError(Exception):
    """A protocol error the transport answers with a JSON-RPC error object.

    Attributes:
        code: The JSON-RPC code.
        message: A short description, safe to show.
        status: The HTTP status.
        data: Optional details.
        headers: Extra response headers.
    """

    def __init__(
        self,
        code: int,
        message: str,
        *,
        status: HTTPStatus = HTTPStatus.BAD_REQUEST,
        data: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Create the error.

        Args:
            code: The JSON-RPC code.
            message: A short description, safe to show.
            status: The HTTP status (400 unless said otherwise).
            data: Optional details.
            headers: Extra response headers.
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.data = data
        self.headers: dict[str, str] = dict(headers or {})

    def response(self, request_id: RequestId | None) -> JsonRpcErrorResponse:
        """Return the error response for a request (`None` when its id could not be read)."""
        return JsonRpcErrorResponse(
            id=request_id,
            error=JsonRpcError(code=self.code, message=self.message, data=self.data),
        )


class MethodNotFound(McpError):
    """A method the server does not answer: HTTP 404 with -32601."""

    def __init__(self, method: str) -> None:
        """Create the error.

        Args:
            method: The method asked for; it is not echoed, since a client may send anything.
        """
        super().__init__(METHOD_NOT_FOUND, "Method not found", status=HTTPStatus.NOT_FOUND)
        self.method = method


class InvalidParams(McpError):
    """Params the method cannot take, or a target that does not exist: HTTP 400 with -32602."""

    def __init__(self, message: str, *, data: Any = None) -> None:
        """Create the error.

        Args:
            message: A short description, safe to show.
            data: Optional details.
        """
        super().__init__(INVALID_PARAMS, message, data=data)


class UnknownTool(InvalidParams):
    """A tool the token may not see (absent, out of scope or out of role), alike: -32602."""

    def __init__(self, name: str) -> None:
        """Create the error.

        Args:
            name: The tool asked for, echoed as the client sent it (cut to 120 characters).
        """
        super().__init__(f"Unknown tool: {name[:NAME_ECHOED]}")
        self.name = name
