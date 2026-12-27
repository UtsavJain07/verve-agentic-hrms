"""Writing, listing and verifying the audit log.

Every change is recorded by `record()` in the same transaction as the change itself, so the two
commit or roll back together. The actor, channel and request id come from the transaction's
request context, and so do the assistant's run and an MCP client's access token when there is
one. Values pass through `jsonable()` and secrets are redacted before they are stored.

The database chains each row when it commits (migration 0004). `verify()` recomputes the whole
chain in one SQL query with the same canonical form, and reports the first event that does not
match. The canonical form holds the access token's id only on a row that has one (migration
0037), so the rows written before the token existed keep their hashes.
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from pydantic_core import to_jsonable_python
from sqlalchemy import ColumnElement, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.context import Channel
from verve.core.db import session_clock
from verve.core.pagination import decode_cursor, key_int, page_of
from verve.core.rls import session_context
from verve.modules.audit.models import AuditLog
from verve.modules.audit.schemas import AuditActor, AuditEvent, AuditVerifyResult

REDACTED: Final = "[redacted]"
# Keys whose values never reach the audit log, at any depth.
SECRET_KEYS: Final = frozenset(
    {"password", "password_hash", "new_password", "current_password", "token", "token_hash"}
    | {"access_token", "refresh_token", "secret"}
)
EVENTS_LISTING: Final = "audit:seq"

_VERIFY: Final = text(
    """
    WITH chain AS (
        SELECT
            a.seq,
            a.chain_seq,
            a.prev_hash,
            a.hash,
            sha256(a.prev_hash || convert_to(audit.canonical(a), 'UTF8')) AS expected_hash,
            lag(a.hash) OVER (ORDER BY a.chain_seq) AS previous_hash,
            lag(a.chain_seq) OVER (ORDER BY a.chain_seq) AS previous_chain_seq
        FROM audit.audit_log a
        WHERE a.chain_seq IS NOT NULL
    ),
    problems AS (
        SELECT
            seq,
            chain_seq,
            CASE
                WHEN chain_seq <> coalesce(previous_chain_seq, 0) + 1 THEN 'missing event'
                WHEN prev_hash IS DISTINCT FROM
                    coalesce(previous_hash, decode(repeat('00', 32), 'hex')) THEN 'broken link'
                WHEN hash IS DISTINCT FROM expected_hash THEN 'hash mismatch'
            END AS reason
        FROM chain
    )
    SELECT
        (SELECT count(*) FROM chain) AS checked,
        (SELECT min(seq) FROM audit.audit_log WHERE chain_seq IS NULL) AS first_unchained_seq,
        first_problem.seq AS first_broken_seq,
        first_problem.reason
    FROM (SELECT 1) AS one
    LEFT JOIN LATERAL (
        SELECT seq, reason FROM problems WHERE reason IS NOT NULL ORDER BY chain_seq LIMIT 1
    ) AS first_problem ON true
    """
)

NameLookup = Callable[[AsyncSession, set[uuid.UUID]], Awaitable[Mapping[uuid.UUID, str]]]
"""Returns display names of users by id; the audit module does not know where names live."""


class AuditContextMissingError(RuntimeError):
    """A change was about to be recorded without a request context: a bug in the caller."""


@dataclass(frozen=True, slots=True)
class EventFilters:
    """Filters of the audit event list; `None` means "any".

    Attributes:
        entity_type: Only events about this kind of thing.
        entity_id: Only events about this thing.
        actor_user_id: Only events by this user.
        action: Only this action.
    """

    entity_type: str | None = None
    entity_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = None
    action: str | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        """Return the SQL conditions of the filters that are set."""
        conditions = []
        if self.entity_type is not None:
            conditions.append(AuditLog.entity_type == self.entity_type)
        if self.entity_id is not None:
            conditions.append(AuditLog.entity_id == self.entity_id)
        if self.actor_user_id is not None:
            conditions.append(AuditLog.actor_user_id == self.actor_user_id)
        if self.action is not None:
            conditions.append(AuditLog.action == self.action)
        return conditions


def jsonable(values: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return `values` as plain JSON data, with secrets replaced by `[redacted]`.

    Ids, dates, decimals and enums become strings; nested mappings and lists are redacted too.
    """
    if values is None:
        return None
    # A mapping stays a mapping through both steps.
    return cast("dict[str, Any]", _redact(to_jsonable_python(dict(values))))


def changed_fields(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Keep only the fields whose value changed, for a compact before/after pair.

    Args:
        before: The fields before the change.
        after: The fields after the change.

    Returns:
        The changed fields' old values, and their new values.
    """
    keys = [key for key in after if before.get(key) != after[key]]
    return {key: before.get(key) for key in keys}, {key: after[key] for key in keys}


async def record(  # noqa: PLR0913 - keyword-only, one per audit column
    session: AsyncSession,
    *,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    """Record one change in the audit log, in the session's current transaction.

    The context gives the actor, the channel, the request id, the run's id for the assistant's
    work, and the access token's id for an MCP client's.

    Args:
        session: The session that made the change.
        action: What happened, such as `employee.transferred`.
        entity_type: The kind of thing it happened to, such as `employee`.
        entity_id: The id of that thing.
        before: The changed fields before the change.
        after: The changed fields after the change.
        actor_user_id: Who acted, when the context does not say: a sign-in runs as the system
            but is the signing-in user's action. Defaults to the context's user.

    Raises:
        AuditContextMissingError: If the session has no request context.
    """
    context = session_context(session)
    if context is None:
        raise AuditContextMissingError("A change was made without a request context.")
    # A plain INSERT without RETURNING: most roles may add audit rows but not read them.
    await session.execute(
        insert(AuditLog).values(
            at=session_clock(session).now(),
            actor_user_id=actor_user_id if actor_user_id is not None else context.user_id,
            channel=context.channel,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=jsonable(before),
            after=jsonable(after),
            request_id=context.request_id,
            # Set for the assistant's work: the run that made the change.
            run_id=context.run_id,
            # Set for an MCP client's work: the access token it used, which the hash covers.
            token_id=context.token_id,
        )
    )


async def event_page(
    session: AsyncSession,
    conditions: Sequence[ColumnElement[bool]],
    *,
    cursor: str | None,
    limit: int,
    names: NameLookup,
) -> tuple[list[AuditEvent], str | None]:
    """Return one page of audit events, newest first.

    Args:
        session: The session; row-level security decides which events it sees.
        conditions: Which events to list.
        cursor: The `next_cursor` of the previous page, if any.
        limit: The page size.
        names: Looks up the actors' names.

    Returns:
        The events and the next page's cursor.
    """
    query = select(AuditLog).where(*conditions)
    if cursor is not None:
        (after_seq,) = decode_cursor(cursor, EVENTS_LISTING, [key_int])
        query = query.where(AuditLog.seq < after_seq)
    rows = (await session.scalars(query.order_by(AuditLog.seq.desc()).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, EVENTS_LISTING, lambda row: [row.seq])
    actor_ids = {row.actor_user_id for row in page if row.actor_user_id is not None}
    actor_names = await names(session, actor_ids)
    return [to_event(row, actor_names) for row in page], next_cursor


def to_event(row: AuditLog, names: Mapping[uuid.UUID, str]) -> AuditEvent:
    """Build the response body of one audit row; unknown actors show their id."""
    actor = None
    if row.actor_user_id is not None:
        name = names.get(row.actor_user_id, str(row.actor_user_id))
        actor = AuditActor(user_id=row.actor_user_id, name=name)
    return AuditEvent(
        seq=row.seq,
        chain_seq=row.chain_seq,
        at=row.at,
        actor=actor,
        channel=Channel(row.channel),
        action=row.action,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        before=row.before,
        after=row.after,
        request_id=row.request_id,
    )


async def verify(session: AsyncSession) -> AuditVerifyResult:
    """Recompute the hash chain and report the first event that does not match.

    Args:
        session: A system session: the chain includes events a reader may not see.

    Returns:
        Whether the chain is intact, how many events were checked, and the first broken one.
    """
    row = (await session.execute(_VERIFY)).one()
    first_broken_seq, reason = row.first_broken_seq, row.reason
    if row.first_unchained_seq is not None and (
        first_broken_seq is None or row.first_unchained_seq < first_broken_seq
    ):
        first_broken_seq, reason = row.first_unchained_seq, "unchained event"
    return AuditVerifyResult(
        ok=first_broken_seq is None,
        checked=row.checked,
        first_broken_seq=first_broken_seq,
        reason=reason,
        verified_at=session_clock(session).now(),
    )


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        # Any spelling of a secret's name counts: `Password` is as secret as `password`.
        return {
            key: REDACTED if str(key).lower() in SECRET_KEYS else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value
