"""The MCP wire protocol: JSON-RPC 2.0 messages and the models of revision 2026-07-28.

The modern revision is stateless: there is no handshake and no session, and every request's
`params._meta` names its protocol revision, the client and the client's capabilities. Every result
carries `resultType`; the results of discovery, the lists and resource reads also say how long a
client may cache them (`ttlMs`, `cacheScope`). The server's identity travels in the result's
`_meta`. The legacy revisions (2025-11-25 and 2025-06-18) open with `initialize`, which Verve
answers statelessly, issuing no session.

Field names follow the specification's camelCase on the wire and snake_case in Python: every model
here reads either and writes camelCase (`wire()`), leaving out fields that are not set. `_meta`
is the one name the alias generator cannot produce, so it is spelled out.
"""

import base64
import binascii
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator
from pydantic.alias_generators import to_camel

JSONRPC_VERSION: Final = "2.0"

# Protocol revisions.
MODERN: Final = "2026-07-28"
LEGACY: Final = ("2025-11-25", "2025-06-18")

# JSON-RPC's own error codes.
PARSE_ERROR: Final = -32700
INVALID_REQUEST: Final = -32600
METHOD_NOT_FOUND: Final = -32601
INVALID_PARAMS: Final = -32602
INTERNAL_ERROR: Final = -32603
# The codes MCP defines (renumbered in 2026-07-28); on HTTP each is sent with status 400.
HEADER_MISMATCH: Final = -32020
MISSING_REQUIRED_CLIENT_CAPABILITY: Final = -32021
UNSUPPORTED_PROTOCOL_VERSION: Final = -32022
# Verve's refusal past a rate limit (HTTP 429). The code sits in the specification's legacy
# sub-range (-32000 to -32019), which new codes should avoid; kept because clients already know it.
RATE_LIMITED: Final = -32000

# The HTTP headers that mirror the body. `Mcp-Name` carries `params.name` or `params.uri`.
HEADER_PROTOCOL_VERSION: Final = "MCP-Protocol-Version"
HEADER_METHOD: Final = "Mcp-Method"
HEADER_NAME: Final = "Mcp-Name"
# A header value outside safe ASCII is sent as `=?base64?<base64 of its UTF-8>?=`.
BASE64_PREFIX: Final = "=?base64?"
BASE64_SUFFIX: Final = "?="

# The `_meta` keys the specification reserves that Verve reads or writes.
META: Final = "_meta"
META_PROTOCOL_VERSION: Final = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_INFO: Final = "io.modelcontextprotocol/clientInfo"
META_CLIENT_CAPABILITIES: Final = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO: Final = "io.modelcontextprotocol/serverInfo"


class Method(StrEnum):
    """The methods Verve's server answers; any other is HTTP 404 with -32601."""

    DISCOVER = "server/discover"
    # The legacy revisions' opening request and liveness check; 2026-07-28 removed both.
    INITIALIZE = "initialize"
    PING = "ping"
    TOOLS_LIST = "tools/list"
    TOOLS_CALL = "tools/call"
    RESOURCES_LIST = "resources/list"
    RESOURCES_TEMPLATES_LIST = "resources/templates/list"
    RESOURCES_READ = "resources/read"
    PROMPTS_LIST = "prompts/list"
    PROMPTS_GET = "prompts/get"


# The methods whose request names its target, so needs the `Mcp-Name` header; they are also the
# only ones whose result may be an input-required result.
NAMED_METHODS: Final = frozenset({Method.TOOLS_CALL, Method.RESOURCES_READ, Method.PROMPTS_GET})


class WireModel(BaseModel):
    """A protocol model: camelCase on the wire, snake_case in Python; unknown fields ignored."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        extra="ignore",
        frozen=True,
    )

    def wire(self) -> dict[str, Any]:
        """Return the model as the wire carries it: camelCase, unset fields left out."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


# --- JSON-RPC ---

type RequestId = StrictStr | StrictInt
"""A request's id: a string or an integer (never null, never a boolean)."""


class JsonRpcRequest(WireModel):
    """A request: it has an id, so it gets a response."""

    jsonrpc: Literal["2.0"]
    id: RequestId
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class JsonRpcNotification(WireModel):
    """A notification: no id, so no response (HTTP 202, no body)."""

    jsonrpc: Literal["2.0"]
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class JsonRpcError(WireModel):
    """An error object: the code, a short message and optional details."""

    code: int
    message: str
    data: Any = None


class JsonRpcErrorResponse(WireModel):
    """An error response; `id` is null when the request's id could not be read."""

    jsonrpc: Literal["2.0"] = JSONRPC_VERSION
    id: RequestId | None
    error: JsonRpcError

    def wire(self) -> dict[str, Any]:
        """Return the response, keeping `"id": null`, which JSON-RPC requires."""
        return {"jsonrpc": self.jsonrpc, "id": self.id, "error": self.error.wire()}


class JsonRpcResultResponse(WireModel):
    """A successful response."""

    jsonrpc: Literal["2.0"] = JSONRPC_VERSION
    id: RequestId
    result: dict[str, Any]


# --- Common shapes ---


class ResultType(StrEnum):
    """Whether a result is final or asks the client for input first."""

    COMPLETE = "complete"
    INPUT_REQUIRED = "input_required"


class CacheScope(StrEnum):
    """Who may share a cached result: anyone, or only the same authorization (a token's)."""

    PUBLIC = "public"
    PRIVATE = "private"


class Implementation(WireModel):
    """A client's or server's name and version."""

    name: str
    version: str
    title: str | None = None
    description: str | None = None
    website_url: str | None = None


class ListChangedCapability(WireModel):
    """Whether the server announces changes to a list; Verve's lists never change mid-use."""

    list_changed: bool = False


class ResourcesCapability(WireModel):
    """The server's resource capabilities: no subscriptions, no change announcements."""

    subscribe: bool = False
    list_changed: bool = False


class ServerCapabilities(WireModel):
    """What the server offers."""

    tools: ListChangedCapability | None = None
    resources: ResourcesCapability | None = None
    prompts: ListChangedCapability | None = None


class ElicitationCapability(WireModel):
    """The client's elicitation modes; an empty object means form only."""

    form: dict[str, Any] | None = None
    url: dict[str, Any] | None = None


class ClientCapabilities(WireModel):
    """What the client declared on this request; `{}` means nothing optional."""

    elicitation: ElicitationCapability | None = None

    @property
    def form_elicitation(self) -> bool:
        """Whether the client can show a confirmation form (`form`, or an empty object)."""
        declared = self.elicitation
        return declared is not None and (declared.form is not None or declared.url is None)


class RequestMeta(WireModel):
    """A modern request's `_meta`: its revision, its client's capabilities and its client."""

    protocol_version: str = Field(alias=META_PROTOCOL_VERSION)
    client_capabilities: ClientCapabilities = Field(alias=META_CLIENT_CAPABILITIES)
    client_info: Implementation | None = Field(default=None, alias=META_CLIENT_INFO)


class RequestParams(WireModel):
    """Every request's params; `_meta` is required on modern requests, absent on legacy ones."""

    meta: RequestMeta | None = Field(default=None, alias=META)


class PaginatedParams(RequestParams):
    """A list request's params; Verve's lists fit one page, so the cursor is ignored."""

    cursor: str | None = None


class Result(WireModel):
    """Every modern result: its type, and optional `_meta`."""

    result_type: ResultType = ResultType.COMPLETE
    meta: dict[str, Any] | None = Field(default=None, alias=META)


class CacheableResult(Result):
    """A result a client may cache for `ttl_ms` milliseconds within `cache_scope`."""

    ttl_ms: int = Field(ge=0)
    cache_scope: CacheScope


# --- Discovery ---


class DiscoverResult(CacheableResult):
    """The answer to `server/discover`; the server's identity is in `_meta`."""

    supported_versions: list[str]
    capabilities: ServerCapabilities
    instructions: str | None = None


# --- Elicitation and input-required results ---


class ElicitRequestFormParams(WireModel):
    """A form the client shows the person: a message and a flat schema of simple fields."""

    mode: Literal["form"] = "form"
    message: str
    requested_schema: dict[str, Any]


class ElicitRequest(WireModel):
    """An input request asking the client to show a form (no `jsonrpc`, no `id`)."""

    method: Literal["elicitation/create"] = "elicitation/create"
    params: ElicitRequestFormParams


class ElicitAction(StrEnum):
    """How the person answered the form."""

    ACCEPT = "accept"
    DECLINE = "decline"
    CANCEL = "cancel"


type ElicitValue = str | int | float | bool | list[str]


class ElicitResult(WireModel):
    """The person's answer: the action and, on `accept`, the form's values."""

    action: ElicitAction
    content: dict[str, ElicitValue] | None = None


class InputRequiredResult(Result):
    """A result asking for input; the client retries the request with `inputResponses`.

    Allowed only on `tools/call`, `resources/read` and `prompts/get`. At least one of
    `input_requests` and `request_state` is present; the state goes back exactly as sent.
    """

    result_type: ResultType = ResultType.INPUT_REQUIRED
    input_requests: dict[str, ElicitRequest] | None = None
    request_state: str | None = None

    @model_validator(mode="after")
    def _asks_for_something(self) -> Self:
        if self.result_type is not ResultType.INPUT_REQUIRED:
            msg = "an input-required result has resultType input_required"
            raise ValueError(msg)
        if self.input_requests is None and self.request_state is None:
            msg = "an input-required result needs inputRequests or requestState"
            raise ValueError(msg)
        return self


class InputResponseParams(RequestParams):
    """The params of a request that may be a retry answering an input-required result."""

    input_responses: dict[str, ElicitResult] | None = None
    request_state: str | None = None


# --- Content ---


class TextContent(WireModel):
    """A block of text."""

    type: Literal["text"] = "text"
    text: str


class ResourceLink(WireModel):
    """A link to a resource the client may read."""

    type: Literal["resource_link"] = "resource_link"
    uri: str
    name: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None


class TextResourceContents(WireModel):
    """A resource's text."""

    uri: str
    mime_type: str | None = None
    text: str


class EmbeddedResource(WireModel):
    """A resource's text inside a message."""

    type: Literal["resource"] = "resource"
    resource: TextResourceContents


type ContentBlock = Annotated[
    TextContent | ResourceLink | EmbeddedResource, Field(discriminator="type")
]


# --- Tools ---


class ToolAnnotations(WireModel):
    """Hints about a tool's behaviour, for the client's display and confirmation policy."""

    title: str | None = None
    read_only_hint: bool | None = None
    destructive_hint: bool | None = None
    idempotent_hint: bool | None = None
    open_world_hint: bool | None = None


class ToolDescriptor(WireModel):
    """A tool as `tools/list` describes it."""

    name: str
    title: str | None = None
    description: str | None = None
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    annotations: ToolAnnotations | None = None


class ListToolsResult(CacheableResult):
    """The answer to `tools/list`."""

    tools: list[ToolDescriptor]
    next_cursor: str | None = None


class CallToolParams(InputResponseParams):
    """A `tools/call` request's params."""

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class CallToolResult(Result):
    """A tool's result; a failure of the tool itself is a result with `is_error`, not an error."""

    content: list[ContentBlock]
    structured_content: Any = None
    is_error: bool = False


# --- Resources ---


class ResourceDescriptor(WireModel):
    """A resource as `resources/list` describes it."""

    uri: str
    name: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None


class ResourceTemplate(WireModel):
    """A family of resources named by an RFC 6570 template."""

    uri_template: str
    name: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None


class ListResourcesResult(CacheableResult):
    """The answer to `resources/list`."""

    resources: list[ResourceDescriptor]
    next_cursor: str | None = None


class ListResourceTemplatesResult(CacheableResult):
    """The answer to `resources/templates/list`."""

    resource_templates: list[ResourceTemplate]
    next_cursor: str | None = None


class ReadResourceParams(InputResponseParams):
    """A `resources/read` request's params."""

    uri: str


class ReadResourceResult(CacheableResult):
    """The answer to `resources/read`."""

    contents: list[TextResourceContents]


# --- Prompts ---


class PromptArgument(WireModel):
    """One argument a prompt takes."""

    name: str
    title: str | None = None
    description: str | None = None
    required: bool = False


class PromptDescriptor(WireModel):
    """A prompt as `prompts/list` describes it."""

    name: str
    title: str | None = None
    description: str | None = None
    arguments: list[PromptArgument] = Field(default_factory=list)


class ListPromptsResult(CacheableResult):
    """The answer to `prompts/list`."""

    prompts: list[PromptDescriptor]
    next_cursor: str | None = None


class GetPromptParams(InputResponseParams):
    """A `prompts/get` request's params; every argument is text."""

    name: str
    arguments: dict[str, str] = Field(default_factory=dict)


class PromptMessage(WireModel):
    """One message of a prompt."""

    role: Literal["user", "assistant"]
    content: ContentBlock


class GetPromptResult(Result):
    """The answer to `prompts/get`."""

    description: str | None = None
    messages: list[PromptMessage]


# --- Legacy revisions ---


class InitializeParams(WireModel):
    """A legacy `initialize` request's params."""

    protocol_version: str
    capabilities: dict[str, Any] = Field(default_factory=dict)
    client_info: Implementation | None = None


class InitializeResult(WireModel):
    """The answer to a legacy `initialize`: no session is issued."""

    protocol_version: str
    capabilities: ServerCapabilities
    server_info: Implementation
    instructions: str | None = None


# --- Error details ---


class UnsupportedVersionData(WireModel):
    """The details of -32022: the revisions the server speaks and the one asked for."""

    supported: list[str]
    requested: str


class MissingCapabilityData(WireModel):
    """The details of -32021: the client capabilities the request needs."""

    required_capabilities: dict[str, Any]


class RateLimitedData(WireModel):
    """The details of a rate-limit refusal: seconds until a retry may succeed."""

    retry_after: int = Field(ge=0)


def decode_header_value(value: str) -> str | None:
    """Return a header's text, decoding the `=?base64?…?=` form.

    Args:
        value: The header as received.

    Returns:
        The text, or `None` if the base64 form does not decode to UTF-8.
    """
    if not (value.startswith(BASE64_PREFIX) and value.endswith(BASE64_SUFFIX)):
        return value
    encoded = value.removeprefix(BASE64_PREFIX).removesuffix(BASE64_SUFFIX)
    try:
        return base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
