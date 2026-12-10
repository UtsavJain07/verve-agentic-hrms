"""Response bodies of the audit endpoints.

The web client is generated from these schemas, so their class names are part of the API.
"""

import uuid
from typing import Any

from pydantic import BaseModel

from verve.core.context import Channel
from verve.core.schemas import Instant


class AuditActor(BaseModel):
    """Who made a change.

    Attributes:
        user_id: The user's id.
        name: Their name, or their email when they have no employee record.
    """

    user_id: uuid.UUID
    name: str


class AuditEvent(BaseModel):
    """One audited change.

    Attributes:
        seq: The event's number, in the order events were written.
        chain_seq: Its position in the hash chain.
        at: When it happened.
        actor: Who made it; `null` for the system.
        channel: Where it came from: `ui`, `agent`, `mcp` or `system`.
        action: What happened, such as `employee.transferred`.
        entity_type: The kind of thing it happened to, such as `employee`.
        entity_id: The id of that thing.
        before: The changed fields before the change.
        after: The changed fields after the change.
        request_id: The request that made the change.
    """

    seq: int
    chain_seq: int | None
    at: Instant
    actor: AuditActor | None
    channel: Channel
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    request_id: str | None


class AuditVerifyResult(BaseModel):
    """The result of recomputing the whole hash chain.

    Attributes:
        ok: Whether every event is intact and linked to the one before it.
        checked: How many chained events were checked.
        first_broken_seq: The `seq` of the first event that fails, if any.
        reason: Why it fails: `hash mismatch` (the event was changed), `broken link` (the event
            before it was changed or replaced), `missing event` (an event before it was deleted)
            or `unchained event` (an event was never chained).
        verified_at: When the check ran.
    """

    ok: bool
    checked: int
    first_broken_seq: int | None
    reason: str | None
    verified_at: Instant
