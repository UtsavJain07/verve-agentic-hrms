"""Who hears of each knowledge event, and what they read.

`RECIPIENTS` and `TEXTS` map each knowledge topic to its rules; the notifications registry merges
them with the other modules'. `document.uploaded` is internal and has none: it only starts the
ingestion of the new version.

- `document.ingested`: the person who uploaded the version hears that it is ready to publish,
  with its count of passages, or why it could not be read.

Messages name documents and people; they never refer to anyone by pronoun.
"""

from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.events.models import Topic
from verve.modules.notifications.rules import (
    Recipient,
    RecipientRule,
    TextRule,
    Wording,
    users_by_id,
)

FAILED: Final = "failed"
UNREADABLE: Final = "The file could not be read."


def version_link(payload: Mapping[str, Any]) -> str:
    """Return the library page of the version an event is about."""
    return f"/app/knowledge/{payload['document_id']}?version={payload['version_id']}"


async def _uploader(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_by_id(session, [payload.get("uploaded_by")])


def _passages(count: int) -> str:
    return f"{count:,} passage" if count == 1 else f"{count:,} passages"


def _ingested(payload: Mapping[str, Any]) -> Wording:
    name = f"{payload['title']} v{payload['version_number']}"
    if payload.get("outcome") == FAILED:
        return Wording(
            title=f"{name} could not be read: {payload.get('reason') or UNREADABLE}",
            body="Upload a copy that can be read: a PDF with a text layer, a Word document "
            "without a password, Markdown or plain text.",
            link=version_link(payload),
        )
    chunks = int(payload.get("chunks", 0))
    waiting = chunks - int(payload.get("embedded", chunks))
    body = "Check its passages in the viewer, then publish it."
    if waiting > 0:
        body += (
            f" {_passages(waiting)} still wait for their embeddings; keyword search "
            "finds them meanwhile."
        )
    return Wording(
        title=f"{name} is ready to publish ({_passages(chunks)})",
        body=body,
        link=version_link(payload),
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {Topic.DOCUMENT_INGESTED: _uploader}
TEXTS: Final[Mapping[Topic, TextRule]] = {Topic.DOCUMENT_INGESTED: _ingested}
