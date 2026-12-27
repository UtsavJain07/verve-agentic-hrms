"""The resources: one's own profile, one's team, and the policies one may read.

`verve://me/profile` and `verve://me/team` need `hr.read`; `verve://policies/{doc_key}` needs
`knowledge.read` and returns the published version's text when the person may read the document.
An unknown or unreadable resource is -32602 "Resource not found", alike. Reads go through the
assistant's own tools and the knowledge library's services, as the person, so row-level security
and each document's audience decide what is found.
"""

import re
from typing import Final

from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from verve.ai.tools.base import Scope
from verve.ai.tools.registry import call_tool
from verve.core.db import session_clock, transaction
from verve.mcp.context import call_context, tool_context
from verve.mcp.errors import InvalidParams
from verve.mcp.protocol import (
    CacheScope,
    ListResourcesResult,
    ListResourceTemplatesResult,
    PaginatedParams,
    ReadResourceParams,
    ReadResourceResult,
    ResourceDescriptor,
    ResourceTemplate,
    TextResourceContents,
)
from verve.mcp.results import as_json, defused
from verve.mcp.schemas import McpDeps, McpRequest
from verve.modules.knowledge.documents import list_documents
from verve.modules.knowledge.models import DocumentRow
from verve.modules.knowledge.versions import version_content
from verve.modules.knowledge.views import in_force_id, versions_of

PROFILE_URI: Final = "verve://me/profile"
TEAM_URI: Final = "verve://me/team"
POLICY_TEMPLATE: Final = "verve://policies/{doc_key}"
POLICY_PREFIX: Final = "verve://policies/"
NOT_FOUND_MESSAGE: Final = "Resource not found"
# The most policies `resources/list` names.
POLICIES_LISTED: Final = 100
JSON_TYPE: Final = "application/json"
MARKDOWN_TYPE: Final = "text/markdown"
# How long a client may keep a list or a read: briefly, since the person's data changes.
LIST_TTL_MS: Final = 300_000
READ_TTL_MS: Final = 60_000
DOC_KEY: Final = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
# The tool behind each of one's own resources, and its arguments. The team is the person's
# own direct reports: `list_team` without a manager would fall back to the team they belong to.
OWN_RESOURCES: Final = {
    PROFILE_URI: ("get_person", {"person": "me"}),
    TEAM_URI: ("list_team", {"manager": "me"}),
}
PROFILE = ResourceDescriptor(
    uri=PROFILE_URI,
    name="my-profile",
    title="My profile",
    description="Your directory card: title, department, office, manager and email.",
    mime_type=JSON_TYPE,
)
TEAM = ResourceDescriptor(
    uri=TEAM_URI,
    name="my-team",
    title="My team",
    description="Your direct reports; empty when nobody reports to you.",
    mime_type=JSON_TYPE,
)
POLICY = ResourceTemplate(
    uri_template=POLICY_TEMPLATE,
    name="policy",
    title="Company policy",
    description="The published text of a company policy you may read, by its key.",
    mime_type=MARKDOWN_TYPE,
)


def target_of(uri: str) -> str | None:
    """Return the resource a URI reads, as the activity log names it: a URI or its template."""
    if uri in OWN_RESOURCES:
        return uri
    if uri.startswith(POLICY_PREFIX):
        return POLICY_TEMPLATE
    return None


async def list_resources(deps: McpDeps, request: McpRequest) -> ListResourcesResult:
    """Answer `resources/list` with what the token's scopes and its person may read.

    Args:
        deps: The request's dependencies.
        request: The request.

    Returns:
        One's profile and team with `hr.read`; with `knowledge.read`, the policies one may read.
    """
    _parsed(PaginatedParams, request)
    scopes = request.verified.scopes
    listed: list[ResourceDescriptor] = []
    if Scope.HR_READ in scopes:
        listed += [PROFILE, TEAM]
    if Scope.KNOWLEDGE_READ in scopes:
        context = call_context(
            request.verified, request_id=request.request_id, client_ip=request.client_ip
        )
        async with transaction(deps.sessions, context) as session:
            page = await list_documents(
                session,
                request.verified.principal,
                category=None,
                q=None,
                include=(),
                cursor=None,
                limit=POLICIES_LISTED,
            )
        listed += [
            ResourceDescriptor(
                uri=f"{POLICY_PREFIX}{card.doc_key}",
                name=card.doc_key,
                title=card.title,
                description=f"Company policy: {card.category.value.replace('_', ' ')}.",
                mime_type=MARKDOWN_TYPE,
            )
            for card in page.items
            if card.current is not None
        ]
    return ListResourcesResult(resources=listed, ttl_ms=LIST_TTL_MS, cache_scope=CacheScope.PRIVATE)


async def list_resource_templates(
    deps: McpDeps,  # noqa: ARG001 - every handler takes the same two
    request: McpRequest,
) -> ListResourceTemplatesResult:
    """Answer `resources/templates/list`: the policy template, with `knowledge.read`."""
    _parsed(PaginatedParams, request)
    templates = [POLICY] if Scope.KNOWLEDGE_READ in request.verified.scopes else []
    return ListResourceTemplatesResult(
        resource_templates=templates, ttl_ms=LIST_TTL_MS, cache_scope=CacheScope.PRIVATE
    )


async def read_resource(deps: McpDeps, request: McpRequest) -> ReadResourceResult:
    """Answer `resources/read`.

    Args:
        deps: The request's dependencies.
        request: The request.

    Returns:
        The resource's one text content.

    Raises:
        InvalidParams: If the params do not fit, or the resource is unknown, outside the token's
            scopes or not readable by its person (-32602 "Resource not found", alike).
    """
    params = _parsed(ReadResourceParams, request)
    scopes = request.verified.scopes
    if params.uri in OWN_RESOURCES and Scope.HR_READ in scopes:
        text = await _own(deps, request, params.uri)
        contents = TextResourceContents(uri=params.uri, mime_type=JSON_TYPE, text=text)
    elif params.uri.startswith(POLICY_PREFIX) and Scope.KNOWLEDGE_READ in scopes:
        text = await _policy(deps, request, params.uri.removeprefix(POLICY_PREFIX))
        contents = TextResourceContents(uri=params.uri, mime_type=MARKDOWN_TYPE, text=text)
    else:
        raise InvalidParams(NOT_FOUND_MESSAGE)
    return ReadResourceResult(
        contents=[contents], ttl_ms=READ_TTL_MS, cache_scope=CacheScope.PRIVATE
    )


async def _own(deps: McpDeps, request: McpRequest, uri: str) -> str:
    """Return one's profile or team as JSON, through the assistant's tool for it."""
    name, arguments = OWN_RESOURCES[uri]
    context = call_context(
        request.verified, request_id=request.request_id, client_ip=request.client_ip
    )
    result = await call_tool(tool_context(deps, context, run_id=request.call_id), name, arguments)
    if not result.ok:
        raise InvalidParams(NOT_FOUND_MESSAGE)
    return as_json(defused(result.data))


async def _policy(deps: McpDeps, request: McpRequest, doc_key: str) -> str:
    """Return the text of the policy's version in effect, when its person may read it."""
    if DOC_KEY.fullmatch(doc_key) is None:
        raise InvalidParams(NOT_FOUND_MESSAGE)
    context = call_context(
        request.verified, request_id=request.request_id, client_ip=request.client_ip
    )
    async with transaction(deps.sessions, context) as session:
        # Row-level security leaves out the documents outside the person's audience.
        document = await session.scalar(
            select(DocumentRow).where(
                DocumentRow.doc_key == doc_key,
                DocumentRow.listed.is_(True),
                DocumentRow.archived_at.is_(None),
            )
        )
        if document is None:
            raise InvalidParams(NOT_FOUND_MESSAGE)
        versions = await versions_of(session, [document.id])
        current = in_force_id(versions.get(document.id, []), session_clock(session).today())
        if current is None:
            raise InvalidParams(NOT_FOUND_MESSAGE)
        content = await version_content(session, current)
    return str(defused(content.text))


def _parsed[ParamsT: BaseModel](model: type[ParamsT], request: McpRequest) -> ParamsT:
    try:
        return model.model_validate(request.params)
    except ValidationError:
        raise InvalidParams("The params do not fit the method.") from None
