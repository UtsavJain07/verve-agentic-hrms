"""Helpers for tests of the policy library: documents, versions and their ingestion.

Policies are uploaded through the API (`upload_policy`, `upload_version`, `publish`) or through
the services as someone who manages the library (`create_policy`, `publish_version`,
`published_policy`), and ingested by running the job on the upload's event (`ingest_version`).
`inconsistencies` reads what breaks the library's consistency: a passage whose audience differs
from its document's, or whose `published` differs from its version being published, and a
document whose `listed` differs from having a published version.
"""

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, LiteralString

import httpx
from sqlalchemy import select

from testkit.databases import fetch_all
from testkit.rls import user_context
from verve.core.db import transaction
from verve.core.security import Principal, Role
from verve.core.storage import CheckedUpload, FileKind
from verve.jobs.deps import JobDeps
from verve.modules.files.storage import PostgresStorage
from verve.modules.knowledge import documents, ingest, versions
from verve.modules.knowledge.models import DocumentCategory, DocumentVersionRow

KNOWLEDGE: Final = "/api/v1/knowledge"
SYNTHETIC_LINE: Final = (
    "SYNTHETIC POLICY. Azulejo Labs is a fictional company; this document is for demonstration "
    "only."
)
PROBE_TITLE: Final = "Probe policy"
PROBE_SECTIONS: Final = {
    "1. Scope": "This probe policy applies to every employee in every office. It exists only for "
    "tests, and nothing in it is a real rule.",
    "2. Requests": "Send a request to probe@example.com at least two working days ahead. Your "
    "manager answers within one working day.",
}
EXTENSIONS: Final = {FileKind.MARKDOWN: "md", FileKind.TEXT: "txt", FileKind.PDF: "pdf"}

# Each consistency rule, as the ids of the rows that break it.
AUDIENCE_DIFFERS: Final = (
    "SELECT c.id FROM app.document_chunks c JOIN app.documents d ON d.id = c.document_id "
    "WHERE (c.acl_roles, c.acl_departments, c.acl_locations) "
    "IS DISTINCT FROM (d.acl_roles, d.acl_departments, d.acl_locations)"
)
PUBLISHED_DIFFERS: Final = (
    "SELECT c.id FROM app.document_chunks c JOIN app.document_versions v ON v.id = c.version_id "
    "WHERE c.published <> (v.status = 'published') OR c.document_id <> v.document_id"
)
LISTED_DIFFERS: Final = (
    "SELECT d.id FROM app.documents d WHERE d.listed <> EXISTS (SELECT 1 FROM "
    "app.document_versions v WHERE v.document_id = d.id AND v.status = 'published')"
)
RULES: Final[Mapping[str, LiteralString]] = {
    "a passage's audience differs from its document's": AUDIENCE_DIFFERS,
    "a passage's published or document differs from its version's": PUBLISHED_DIFFERS,
    "a document's listed differs from having a published version": LISTED_DIFFERS,
}


@dataclass(frozen=True, slots=True)
class Policy:
    """A policy a test created.

    Attributes:
        document_id: The document.
        version_id: Its first version.
    """

    document_id: uuid.UUID
    version_id: uuid.UUID


def inconsistencies(owner_url: str) -> dict[str, list[uuid.UUID]]:
    """Return the rows that break each consistency rule, read as the schema owner; `{}` if none."""
    found: dict[str, list[uuid.UUID]] = {}
    for rule, query in RULES.items():
        ids = [row[0] for row in fetch_all(owner_url, query)]
        if ids:
            found[rule] = ids
    return found


def policy_markdown(
    title: str = PROBE_TITLE, sections: Mapping[str, str] = PROBE_SECTIONS
) -> bytes:
    """Return a small Markdown policy: the synthetic notice, the title, then each section."""
    lines = [SYNTHETIC_LINE, "", f"# {title}", ""]
    for heading, text in sections.items():
        lines += [f"## {heading}", "", text, ""]
    return "\n".join(lines).encode()


def form_fields(**fields: str | Sequence[str] | None) -> dict[str, str | list[str]]:
    """Return form fields for an upload: lists repeat their field, `None` leaves it out."""
    return {
        name: value if isinstance(value, str) else list(value)
        for name, value in fields.items()
        if value is not None
    }


async def upload_policy(
    api: httpx.AsyncClient,
    headers: Mapping[str, str],
    *,
    data: bytes | None = None,
    filename: str = "probe-policy.md",
    title: str = PROBE_TITLE,
    category: str = "general",
    **fields: str | Sequence[str] | None,
) -> httpx.Response:
    """Upload a new policy through the API: the probe policy in Markdown unless `data` is given."""
    return await api.post(
        f"{KNOWLEDGE}/documents",
        data=form_fields(title=title, category=category, **fields),
        files={"file": (filename, policy_markdown(title) if data is None else data)},
        headers=dict(headers),
    )


async def upload_version(
    api: httpx.AsyncClient,
    headers: Mapping[str, str],
    document_id: str | uuid.UUID,
    data: bytes,
    *,
    filename: str = "probe-policy.md",
    **fields: str | Sequence[str] | None,
) -> httpx.Response:
    """Upload a new version of a policy through the API."""
    return await api.post(
        f"{KNOWLEDGE}/documents/{document_id}/versions",
        data=form_fields(**fields),
        files={"file": (filename, data)},
        headers=dict(headers),
    )


async def publish(
    api: httpx.AsyncClient, headers: Mapping[str, str], version: Mapping[str, Any]
) -> httpx.Response:
    """Publish a version through the API, with the row version last read."""
    return await api.post(
        f"{KNOWLEDGE}/versions/{version['id']}/publish",
        headers=dict(headers) | {"If-Match": f'"{version["version"]}"'},
    )


def uploaded_event(owner_url: str, version_id: str | uuid.UUID) -> uuid.UUID:
    """Return the id of the `document.uploaded` event of a version."""
    ((event_id,),) = fetch_all(
        owner_url,
        "SELECT id FROM app.domain_events "
        "WHERE topic = 'document.uploaded' AND payload ->> 'version_id' = %s",
        (str(version_id),),
    )
    event: uuid.UUID = event_id
    return event


async def ingest_version(deps: JobDeps, owner_url: str, version_id: str | uuid.UUID) -> None:
    """Run the ingestion job on a version's upload event, as the worker would."""
    await ingest.run(deps, uploaded_event(owner_url, version_id))


async def create_policy(
    deps: JobDeps,
    principal: Principal,
    *,
    data: bytes | None = None,
    kind: FileKind = FileKind.MARKDOWN,
    title: str = PROBE_TITLE,
    category: DocumentCategory = DocumentCategory.GENERAL,
    roles: Sequence[Role] = (),
    department_ids: Sequence[uuid.UUID] = (),
    location_ids: Sequence[uuid.UUID] = (),
    effective_from: date | None = None,
    doc_key: str | None = None,
) -> Policy:
    """Create a policy and its first version, a draft, through the services as `principal`.

    Args:
        deps: The worker's dependencies: their sessions, as the application connects.
        principal: Someone who manages the library.
        data: The file: the probe policy in Markdown unless given.
        kind: What `data` is.
        title: The policy's title.
        category: Its category.
        roles: The roles it is for; none for everyone.
        department_ids: The departments it is for.
        location_ids: The offices it is for.
        effective_from: The day it takes effect; today when left out.
        doc_key: Its key; the title slugged when left out.

    Returns:
        The document and its draft, which waits for `ingest_version`.
    """
    content = policy_markdown(title) if data is None else data
    upload = CheckedUpload(
        kind=kind,
        data=content,
        sha256=hashlib.sha256(content).digest(),
        filename=f"probe-policy.{EXTENSIONS.get(kind, 'docx')}",
    )
    new = documents.NewDocument(
        title=title,
        category=category,
        doc_key=doc_key,
        audience_roles=list(roles),
        audience_department_ids=list(department_ids),
        audience_location_ids=list(location_ids),
        effective_from=effective_from,
        change_note=None,
        owner_id=None,
    )
    async with transaction(deps.sessions, user_context(principal)) as session:
        document = await documents.create_document(
            session, principal, new, upload, storage=PostgresStorage()
        )
        version_id = await session.scalar(
            select(DocumentVersionRow.id).where(DocumentVersionRow.document_id == document.id)
        )
    assert version_id is not None
    return Policy(document.id, version_id)


async def publish_version(deps: JobDeps, principal: Principal, version_id: uuid.UUID) -> None:
    """Publish an indexed draft through the services as `principal`."""
    async with transaction(deps.sessions, user_context(principal)) as session:
        row = await versions.get_version(session, version_id)
        await versions.publish_version(
            session, principal, version_id, if_match=frozenset({row.version})
        )


async def published_policy(
    deps: JobDeps,
    owner_url: str,
    principal: Principal,
    **upload: Any,
) -> Policy:
    """Create, ingest and publish a policy: `create_policy`'s arguments, then the job, then publish.

    Args:
        deps: The worker's dependencies; their gateway embeds the passages.
        owner_url: The company's schema owner URL, to find the upload's event.
        principal: Someone who manages the library.
        **upload: What `create_policy` takes besides `deps` and `principal`.

    Returns:
        The document and its published version.
    """
    policy = await create_policy(deps, principal, **upload)
    await ingest_version(deps, owner_url, policy.version_id)
    await publish_version(deps, principal, policy.version_id)
    return policy
