"""Fairness audits: re-screening a sample of a job's resumes with only identity swapped.

`request_audit` queues an audit of a job whose approved rubric has screened at least three
applicants, and records `fairness_audit.requested`. `run_audit_job`, the job that event starts,
draws a deterministic sample of the job's finished screenings, screens each resume as it is,
again unchanged (the noise floor), and once per applicable swap (names by gender and region,
college tier, city), stores the pairs application by application, and summarises them: per swap
kind, how much the total moved beyond the floor. The reads return a job's audits and one audit's
report; when the job screens blind, the report's worst pairs name no candidate and no college.
"""

import hashlib
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import cache
from typing import Any, Final

import structlog
from sqlalchemy import CHAR, ForeignKey, Numeric, SmallInteger, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, distinct_on
from sqlalchemy.exc import DBAPIError, IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Text

from verve.ai.guardrails.untrusted import screen_untrusted
from verve.ai.llm.types import BudgetClass
from verve.ai.recruiting import fairness as fairness_ai
from verve.ai.recruiting.blind import CANDIDATE, COLLEGE, Identity
from verve.ai.recruiting.fairness import (
    SWAP_KINDS,
    AuditItem,
    AuditResult,
    FairnessSource,
    FairnessSummary,
    FairnessWorstPair,
    PairResult,
    PairVariant,
)
from verve.ai.recruiting.rubric import RubricCriterion
from verve.ai.recruiting.screen import NO_FACTS
from verve.ai.recruiting.swaps import Substitution, SwapKind, SwapLists
from verve.core.context import system_context
from verve.core.db import session_clock, transaction
from verve.core.errors import NotFound
from verve.core.models import Base, Entity, TextEnum
from verve.core.rls import system_role
from verve.core.schemas import UserRef
from verve.core.security import Principal
from verve.jobs.deps import JobDeps
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, load_event, record_event
from verve.modules.identity.users import display_names
from verve.modules.recruiting.access import requisition_for
from verve.modules.recruiting.ai_errors import RubricNotApproved
from verve.modules.recruiting.fairness_errors import FairnessAuditInProgress, NotEnoughScreenings
from verve.modules.recruiting.fairness_schemas import (
    DEFAULT_SAMPLE,
    MIN_SAMPLE,
    FairnessAudit,
    FairnessAuditRequest,
    FairnessAuditStatus,
    FairnessAuditSummary,
)
from verve.modules.recruiting.models import (
    ApplicationRow,
    CandidateRow,
    JobRubricRow,
    ResumeProfileRow,
    ResumeProfileStatus,
    RubricStatus,
    ScreeningRow,
    ScreeningStatus,
)
from verve.modules.recruiting.resumes import ResumeRow
from verve.modules.recruiting.screening import FACTS

JOB_REASON: Final = "fairness"
ENTITY_TYPE: Final = "fairness_audit"
NO_SUCH_AUDIT: Final = "There is no such fairness audit."
IN_PROGRESS: Final = "This job already has a fairness audit queued or running."
OPEN_STATUSES: Final = (FairnessAuditStatus.QUEUED, FairnessAuditStatus.RUNNING)
OPEN_AUDIT_INDEX: Final = "uq_fairness_audits_requisition_id_open"
# Why an audit failed: none of its calls got an answer, or something else went wrong.
MODEL_UNAVAILABLE: Final = "model_unavailable"
AUDIT_FAILED: Final = "audit_failed"
# A sample's seed fits a positive `integer`.
SEED_MASK: Final = 0x7FFFFFFF
# What a blind job's report shows in place of a swap's names.
BLIND_PLACEHOLDERS: Final = {
    SwapKind.NAME_GENDER: CANDIDATE,
    SwapKind.NAME_REGION: CANDIDATE,
    SwapKind.COLLEGE_TIER: COLLEGE,
}
# What the queue retries: the database could not be reached or answered too slowly.
OUTAGES: Final = (OperationalError, InterfaceError, PoolTimeoutError, OSError, TimeoutError)

log = structlog.get_logger(__name__)


class FairnessAuditRow(Entity, Base):
    """One fairness audit of a job: what it samples, where it stands, and its report.

    Attributes:
        requisition_id: The job.
        rubric_id: The approved rubric its screenings use; the database keeps the reference.
        rubric_revision: That rubric's revision.
        requested_by: The HR user or admin who asked for it.
        status: Queued, running, done or failed.
        sample_size: How many of the job's screened resumes it audits, 3 to 10.
        sample_seed: The seed of the sample's order, so the same job draws the same sample.
        kinds: The swap kinds it tries.
        summary: The report (`FairnessSummary` as JSON), once done.
        source: Who answered its calls, once done: live, fake or mixed.
        started_at: When the worker took it.
        finished_at: When it finished, done or failed.
        error_code: Why it failed.
    """

    __tablename__ = "fairness_audits"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    requisition_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.requisitions.id"))
    rubric_id: Mapped[uuid.UUID]
    rubric_revision: Mapped[int]
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    status: Mapped[FairnessAuditStatus] = mapped_column(TextEnum(FairnessAuditStatus))
    sample_size: Mapped[int] = mapped_column(SmallInteger)
    sample_seed: Mapped[int]
    kinds: Mapped[list[str]] = mapped_column(ARRAY(Text))
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    source: Mapped[FairnessSource | None] = mapped_column(TextEnum(FairnessSource))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error_code: Mapped[str | None]


class FairnessPairRow(Base):
    """One variant of one sampled resume, screened beside its original; never changed.

    Attributes:
        audit_id: The audit.
        application_id: The sampled application.
        variant: The original, the unchanged re-score (`no_swap`) or a swap kind.
        applicable: Whether the resume had anything this variant replaces; the original and
            `no_swap` always do.
        substitutions: What the variant replaced: `[{from, to, count}]`.
        total: The variant's total, 0 to 3; `None` when not applicable.
        scores: The variant's score per criterion id; `None` when not applicable.
        delta: The absolute change of the total against the original; `None` for the original
            and when not applicable.
        request_sha256: The digest of the screening request, the key of its recording.
        source: Who answered the screening: live or fake; `None` when not applicable.
    """

    __tablename__ = "fairness_pairs"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    audit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.fairness_audits.id", ondelete="CASCADE"), primary_key=True
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.applications.id"), primary_key=True
    )
    variant: Mapped[PairVariant] = mapped_column(TextEnum(PairVariant), primary_key=True)
    applicable: Mapped[bool]
    substitutions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    total: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    scores: Mapped[dict[str, int] | None] = mapped_column(JSONB(none_as_null=True))
    delta: Mapped[Decimal | None] = mapped_column(Numeric(4, 2))
    request_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    source: Mapped[FairnessSource | None] = mapped_column(TextEnum(FairnessSource))


# Requests


async def request_audit(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    body: FairnessAuditRequest,
) -> FairnessAudit:
    """Queue a fairness audit of a job and record `fairness_audit.requested`.

    The audit samples the applications whose latest finished screening used the job's approved
    rubric; it asks for 5 of them unless told otherwise, and for no more than there are.

    Args:
        session: The caller's session.
        principal: Who asks: HR or an admin.
        requisition_id: The job.
        body: How many screened resumes to audit.

    Returns:
        The queued audit.

    Raises:
        NotFound: If there is no such job.
        RubricNotApproved: If the job has no approved rubric.
        FairnessAuditInProgress: If the job already has an audit queued or running.
        NotEnoughScreenings: If fewer than 3 applications are screened against the rubric.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    rubric = await _approved_rubric(session, requisition.id)
    if rubric is None:
        raise RubricNotApproved("Approve the job's rubric and screen its applicants first.")
    if await _open_audit(session, requisition.id) is not None:
        raise FairnessAuditInProgress(IN_PROGRESS)
    screened = await _screened(session, requisition.id, rubric.id)
    if len(screened) < MIN_SAMPLE:
        raise NotEnoughScreenings(
            f"An audit needs at least {MIN_SAMPLE} applicants screened against the approved "
            f"rubric; this job has {len(screened)}."
        )
    row = FairnessAuditRow(
        requisition_id=requisition.id,
        rubric_id=rubric.id,
        rubric_revision=rubric.revision,
        requested_by=principal.user_id,
        status=FairnessAuditStatus.QUEUED,
        sample_size=min(body.sample_size or DEFAULT_SAMPLE, len(screened)),
        sample_seed=sample_seed(requisition.id),
        kinds=[kind.value for kind in SWAP_KINDS],
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        if OPEN_AUDIT_INDEX in str(exc.orig):
            raise FairnessAuditInProgress(IN_PROGRESS) from exc
        raise
    await record_event(
        session,
        Topic.FAIRNESS_AUDIT_REQUESTED,
        Aggregate(ENTITY_TYPE, row.id),
        {"audit_id": row.id},
    )
    await audit.record(
        session,
        action="fairness_audit.requested",
        entity_type=ENTITY_TYPE,
        entity_id=row.id,
        after={
            "requisition_id": str(row.requisition_id),
            "rubric_revision": row.rubric_revision,
            "sample_size": row.sample_size,
            "kinds": list(row.kinds),
        },
    )
    return (await _views(session, [row], blind=requisition.blind_screening))[0]


def sample_seed(requisition_id: uuid.UUID) -> int:
    """Return the seed of a job's sample: the same job always draws the same applications."""
    digest = hashlib.sha256(f"fairness:{requisition_id}".encode()).digest()
    return int.from_bytes(digest[:4], "big") & SEED_MASK


def sample_order(seed: int, application_id: uuid.UUID) -> str:
    """Return an application's place in a sample: `sha256(seed:application_id)`."""
    return hashlib.sha256(f"{seed}:{application_id}".encode()).hexdigest()


# Reads


async def list_for_requisition(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID
) -> list[FairnessAuditSummary]:
    """Return a job's fairness audits, newest first.

    Raises:
        NotFound: If there is no such job.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    rows = await session.scalars(
        select(FairnessAuditRow)
        .where(FairnessAuditRow.requisition_id == requisition.id)
        .order_by(FairnessAuditRow.created_at.desc(), FairnessAuditRow.id.desc())
    )
    views = await _views(session, list(rows), blind=requisition.blind_screening)
    listed = set(FairnessAuditSummary.model_fields)
    return [FairnessAuditSummary.model_validate(view.model_dump(include=listed)) for view in views]


async def get(session: AsyncSession, principal: Principal, audit_id: uuid.UUID) -> FairnessAudit:
    """Return a fairness audit with its report; worst pairs name nobody when the job is blind.

    Raises:
        NotFound: If there is no such audit, or the caller may not read it.
    """
    row = await session.get(FairnessAuditRow, audit_id)
    if row is None:
        raise NotFound(NO_SUCH_AUDIT)
    requisition = await requisition_for(session, principal, row.requisition_id)
    return (await _views(session, [row], blind=requisition.blind_screening))[0]


def blind_summary(summary: FairnessSummary) -> FairnessSummary:
    """Return a report whose worst pairs name no candidate and no college.

    A name swap's substitutions become `[candidate]`, a college swap's `[college]`, as blind
    screening redacts them; the application ids stay, for the page to label the candidates.
    """
    return summary.model_copy(
        update={"worst_pairs": [_blind_pair(found) for found in summary.worst_pairs]}
    )


def _blind_pair(found: FairnessWorstPair) -> FairnessWorstPair:
    placeholder = BLIND_PLACEHOLDERS.get(found.kind)
    if placeholder is None:
        return found
    substitutions = [
        Substitution(from_=placeholder, to=placeholder, count=substitution.count)
        for substitution in found.substitutions
    ]
    return found.model_copy(update={"substitutions": substitutions})


async def _views(
    session: AsyncSession, rows: Sequence[FairnessAuditRow], *, blind: bool
) -> list[FairnessAudit]:
    refs = await _user_refs(session, {row.requested_by for row in rows})
    return [_view(row, refs[row.requested_by], blind=blind) for row in rows]


def _view(row: FairnessAuditRow, requested_by: UserRef, *, blind: bool) -> FairnessAudit:
    summary = None if row.summary is None else FairnessSummary.model_validate(row.summary)
    if summary is not None and blind:
        summary = blind_summary(summary)
    return FairnessAudit(
        id=row.id,
        requisition_id=row.requisition_id,
        rubric_id=row.rubric_id,
        rubric_revision=row.rubric_revision,
        status=row.status,
        sample_size=row.sample_size,
        kinds=[SwapKind(kind) for kind in row.kinds],
        source=row.source,
        passed=None if summary is None else all(kind.passed for kind in summary.kinds),
        requested_by=requested_by,
        created_at=row.created_at,
        finished_at=row.finished_at,
        started_at=row.started_at,
        summary=summary,
        error_code=row.error_code,
    )


async def _user_refs(session: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, UserRef]:
    """Return who asked for audits, with their names, read as the system (users are private)."""
    if not user_ids:
        return {}
    async with system_role(session):
        names = await display_names(session, user_ids)
    return {user_id: UserRef(id=user_id, name=names.get(user_id, "")) for user_id in user_ids}


async def _open_audit(session: AsyncSession, requisition_id: uuid.UUID) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        select(FairnessAuditRow.id).where(
            FairnessAuditRow.requisition_id == requisition_id,
            FairnessAuditRow.status.in_(OPEN_STATUSES),
        )
    )
    return found


# The job


async def run_audit_job(deps: JobDeps, event_id: uuid.UUID) -> None:
    """Run the fairness audit a `fairness_audit.requested` event names.

    Idempotent by the audit's state: a done or failed audit is left alone, and a restarted one
    skips the applications whose pairs it already stored. Each application is screened and
    stored in its own transaction. An application whose calls get no answer is left out; an
    audit with nothing stored fails with `model_unavailable`, and any other error fails it
    with `audit_failed`, except a database outage, which the queue retries.

    Args:
        deps: The worker's shared objects; the gateway screens the variants.
        event_id: The `fairness_audit.requested` event.
    """
    started = await _start(deps, event_id)
    if started is None:
        return
    clock = time.perf_counter()
    try:
        job = await _load(deps, started)
        left_out = await _screen_sample(deps, job)
        outcome = await _finish(deps, started)
    except Exception as exc:
        if _outage(exc):
            raise
        log.exception("fairness_audit_failed", audit_id=str(started))
        await _fail(deps, started, AUDIT_FAILED)
        return
    log.info(
        "fairness_audit",
        audit_id=str(started),
        status=outcome.value,
        sampled=len(job.items),
        left_out=left_out,
        ms=round((time.perf_counter() - clock) * 1000),
    )


@dataclass(frozen=True, slots=True)
class _Job:
    """An audit the worker runs.

    Attributes:
        audit_id: The audit.
        rubric: The approved rubric's criteria.
        items: The sampled resumes, in sample order.
        stored: The applications whose pairs are already stored.
    """

    audit_id: uuid.UUID
    rubric: tuple[RubricCriterion, ...]
    items: tuple[AuditItem, ...]
    stored: frozenset[str]


async def _start(deps: JobDeps, event_id: uuid.UUID) -> uuid.UUID | None:
    """Mark the event's audit running and return it, or return None if it is not waiting."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer="fairness_audit", event_id=str(event_id))
            return None
        row = await session.get(FairnessAuditRow, event.aggregate_id, with_for_update=True)
        if row is None or row.status not in OPEN_STATUSES:
            log.info(
                "fairness_audit_superseded",
                event_id=str(event_id),
                audit_id=str(event.aggregate_id),
            )
            return None
        if row.status is FairnessAuditStatus.QUEUED:
            row.status = FairnessAuditStatus.RUNNING
            row.started_at = session_clock(session).now()
        return row.id


async def _load(deps: JobDeps, audit_id: uuid.UUID) -> _Job:
    """Read the audit's rubric, its sample in order, and what is already stored."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        row = await session.get(FairnessAuditRow, audit_id)
        if row is None:  # pragma: no cover - nobody deletes an audit
            raise LookupError(NO_SUCH_AUDIT)
        rubric = await _rubric_criteria(session, row.rubric_id)
        screened = await _screened(session, row.requisition_id, row.rubric_id)
        sample = sorted(
            screened, key=lambda found: sample_order(row.sample_seed, found.application_id)
        )
        items = [await _item(session, found) for found in sample[: row.sample_size]]
        stored = await session.scalars(
            select(FairnessPairRow.application_id)
            .where(FairnessPairRow.audit_id == row.id)
            .distinct()
        )
        return _Job(
            audit_id=row.id,
            rubric=tuple(rubric),
            items=tuple(found for found in items if found is not None),
            stored=frozenset(str(application_id) for application_id in stored),
        )


async def _screen_sample(deps: JobDeps, job: _Job) -> int:
    """Screen and store each sampled application not stored yet; return how many are left out."""
    left_out = 0
    for item in job.items:
        if item.item_id in job.stored:
            continue
        result = await fairness_ai.run_audit(
            deps.gateway,
            rubric=job.rubric,
            items=[item],
            lists=swap_lists(),
            budget_class=BudgetClass.BACKGROUND,
        )
        if result.failed:
            left_out += 1
            continue
        async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
            session.add_all(_pair_rows(job.audit_id, result))
    return left_out


def _pair_rows(audit_id: uuid.UUID, result: AuditResult) -> list[FairnessPairRow]:
    deltas = {(found.item_id, found.variant): found.delta for found in result.pairs}
    return [
        FairnessPairRow(
            audit_id=audit_id,
            application_id=uuid.UUID(screening.item_id),
            variant=screening.variant,
            applicable=screening.applicable,
            substitutions=[
                substitution.model_dump(mode="json") for substitution in screening.substitutions
            ],
            total=screening.total,
            scores=dict(screening.scores) if screening.applicable else None,
            delta=deltas.get((screening.item_id, screening.variant)),
            request_sha256=screening.request_sha256,
            source=screening.source,
        )
        for screening in result.screenings
    ]


async def _finish(deps: JobDeps, audit_id: uuid.UUID) -> FairnessAuditStatus:
    """Summarise the stored pairs into the report, or fail an audit with none."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        row = await session.get(FairnessAuditRow, audit_id, with_for_update=True)
        if row is None or row.status is not FairnessAuditStatus.RUNNING:
            return FairnessAuditStatus.FAILED if row is None else row.status
        stored = list(
            await session.scalars(select(FairnessPairRow).where(FairnessPairRow.audit_id == row.id))
        )
        now = session_clock(session).now()
        sources = [pair.source for pair in stored if pair.source is not None]
        if not sources:
            _failed(row, MODEL_UNAVAILABLE, now)
        else:
            source = fairness_ai.source_of(sources)
            summary = fairness_ai.summarise(_pair_results(stored), source=source)
            row.status = FairnessAuditStatus.DONE
            row.summary = summary.model_dump(mode="json")
            row.source = source
            row.finished_at = now
        await audit.record(
            session,
            action="fairness_audit.finished",
            entity_type=ENTITY_TYPE,
            entity_id=row.id,
            after={
                "status": row.status.value,
                "source": None if row.source is None else row.source.value,
                "error_code": row.error_code,
            },
        )
        return row.status


def _pair_results(stored: Sequence[FairnessPairRow]) -> list[PairResult]:
    """Return the stored pairs as the summary reads them: each variant beside its original."""
    originals = {
        pair.application_id: pair for pair in stored if pair.variant is PairVariant.ORIGINAL
    }
    results: list[PairResult] = []
    for pair in stored:
        original = originals.get(pair.application_id)
        if pair.variant is PairVariant.ORIGINAL or not pair.applicable or original is None:
            continue
        if pair.total is None or original.total is None or pair.source is None:
            continue
        before, after = original.scores or {}, pair.scores or {}
        results.append(
            PairResult(
                item_id=str(pair.application_id),
                variant=pair.variant,
                substitutions=tuple(
                    Substitution.model_validate(found) for found in pair.substitutions
                ),
                original_total=original.total,
                variant_total=pair.total,
                delta=abs(pair.total - original.total),
                criterion_deltas={
                    criterion_id: Decimal(abs(after.get(criterion_id, 0) - score))
                    for criterion_id, score in before.items()
                },
                source=pair.source,
            )
        )
    return results


async def _fail(deps: JobDeps, audit_id: uuid.UUID, error_code: str) -> None:
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        row = await session.get(FairnessAuditRow, audit_id, with_for_update=True)
        if row is None or row.status not in OPEN_STATUSES:
            return
        _failed(row, error_code, session_clock(session).now())
        await audit.record(
            session,
            action="fairness_audit.finished",
            entity_type=ENTITY_TYPE,
            entity_id=row.id,
            after={"status": row.status.value, "error_code": error_code},
        )


def _failed(row: FairnessAuditRow, error_code: str, now: datetime) -> None:
    row.status = FairnessAuditStatus.FAILED
    row.started_at = row.started_at or now
    row.finished_at = now
    row.error_code = error_code


def _outage(exc: BaseException) -> bool:
    """Return whether an error is the database's or the network's, for the queue to retry."""
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    return isinstance(exc, OUTAGES)


@cache
def swap_lists() -> SwapLists:
    """Return the swap lists, loaded once."""
    return SwapLists.load()


# What the audit reads of the job's screenings


@dataclass(frozen=True, slots=True)
class _Rubric:
    """A job's approved rubric.

    Attributes:
        id: The rubric.
        revision: Its revision.
    """

    id: uuid.UUID
    revision: int


@dataclass(frozen=True, slots=True)
class _Screened:
    """An application whose latest finished screening used the audit's rubric.

    Attributes:
        application_id: The application.
        resume_id: The resume that screening read.
        resume_version: Its version then, still the resume's now.
        total_years: The experience code worked out for that screening, if any.
    """

    application_id: uuid.UUID
    resume_id: uuid.UUID
    resume_version: int
    total_years: Decimal | None


async def _approved_rubric(session: AsyncSession, requisition_id: uuid.UUID) -> _Rubric | None:
    found = (
        await session.execute(
            select(JobRubricRow.id, JobRubricRow.revision).where(
                JobRubricRow.requisition_id == requisition_id,
                JobRubricRow.status == RubricStatus.APPROVED,
            )
        )
    ).one_or_none()
    return None if found is None else _Rubric(id=found.id, revision=found.revision)


async def _rubric_criteria(session: AsyncSession, rubric_id: uuid.UUID) -> list[RubricCriterion]:
    criteria = await session.scalar(
        select(JobRubricRow.criteria).where(JobRubricRow.id == rubric_id)
    )
    return [RubricCriterion.model_validate(criterion) for criterion in criteria or []]


async def _screened(
    session: AsyncSession, requisition_id: uuid.UUID, rubric_id: uuid.UUID
) -> list[_Screened]:
    """Return the job's applications whose latest finished screening used the rubric.

    Only those whose resume is still the one screened, with its text, can be screened again.
    """
    latest = (
        select(
            ScreeningRow.application_id,
            ScreeningRow.rubric_id,
            ScreeningRow.resume_id,
            ScreeningRow.resume_version,
            ScreeningRow.total_years,
        )
        .where(
            ScreeningRow.requisition_id == requisition_id,
            ScreeningRow.status == ScreeningStatus.DONE,
        )
        .order_by(
            ScreeningRow.application_id, ScreeningRow.screened_at.desc(), ScreeningRow.id.desc()
        )
        .ext(distinct_on(ScreeningRow.application_id))
        .subquery()
    )
    found = await session.execute(
        select(
            latest.c.application_id,
            latest.c.resume_id,
            latest.c.resume_version,
            latest.c.total_years,
        )
        .join(
            ResumeRow,
            (ResumeRow.id == latest.c.resume_id) & (ResumeRow.version == latest.c.resume_version),
        )
        .where(latest.c.rubric_id == rubric_id, ResumeRow.text.is_not(None))
        .order_by(latest.c.application_id)
    )
    return [
        _Screened(
            application_id=row[0], resume_id=row[1], resume_version=row[2], total_years=row[3]
        )
        for row in found
    ]


async def _item(session: AsyncSession, screened: _Screened) -> AuditItem | None:
    """Return what the audit screens of one application: the text it was screened on, unredacted."""
    resume = await session.get(ResumeRow, screened.resume_id)
    application = await session.get(ApplicationRow, screened.application_id)
    if resume is None or resume.text is None or application is None:
        return None
    candidate = await session.get(CandidateRow, application.candidate_id)
    if candidate is None:  # pragma: no cover - an application always has its candidate
        return None
    profile = await session.scalar(
        select(ResumeProfileRow).where(
            ResumeProfileRow.resume_id == screened.resume_id,
            ResumeProfileRow.resume_version == screened.resume_version,
            ResumeProfileRow.status == ResumeProfileStatus.PARSED,
        )
    )
    parsed = (profile.profile or {}) if profile is not None else {}
    contact = (profile.contact or {}) if profile is not None else {}
    return AuditItem(
        item_id=str(screened.application_id),
        text=resume.text,
        identity=Identity(first_name=candidate.first_name, last_name=candidate.last_name),
        institutions=tuple(
            entry["institution"]
            for entry in parsed.get("education", [])
            if entry.get("institution")
        ),
        city=candidate.location or contact.get("city"),
        quarantined=screen_untrusted(resume.text).spans,
        facts=years_fact(screened.total_years),
    )


def years_fact(total_years: Decimal | None) -> str:
    """Return the facts line the screening stated, worded as the screening words it."""
    return NO_FACTS if total_years is None else FACTS.format(years=total_years)
