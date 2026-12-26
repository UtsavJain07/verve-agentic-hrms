"""AI screening of a job's applications against its approved rubric, in the background.

`request_batch` queues a batch of a job's open applications with an extracted resume and records
`screening.requested`; `run_batch`, the job that event starts, screens each application in its
own transaction, in the order they applied: it checks the resume for instructions aimed at an
AI, parses it into a profile, redacts it when the job screens blind, screens it, and stores the
scores and the verified evidence. A restarted batch skips what it already screened. Screening
never moves an application. The reads rank a job's screenings and return one with everything a
reviewer checks it against.

An answer that does not fit the schema fails that application's screening, and the batch goes
on. A refusal (the AI quota or budget spent, or no model available) stops the batch: what it
screened stays, the refused application and those after it end failed with the refusal's class
(so "Screen the rest" queues them), and the batch names the refusal. A replay
without a recording fails the batch and raises, so a stack replaying the wrong recordings fails
loudly.

Blind mode is the job's setting at the time of a read: a blind job's reads name applicants by
their label ("Candidate 07", their place by application time in the job), show the redacted
text and hide the resume. A screening made before the job turned blind shows its text, quotes
and rationales redacted, without the quotes' spans, which belong to the text it saw.
"""

import hashlib
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import cache, partial
from typing import Final

import structlog
from sqlalchemy import desc, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.guardrails.guard import score_text
from verve.ai.guardrails.untrusted import UntrustedReason, screen_untrusted
from verve.ai.llm.errors import (
    BudgetExceeded,
    CassetteMiss,
    ModelOutputError,
    ProviderUnavailable,
    QuotaExhausted,
)
from verve.ai.llm.types import BudgetClass
from verve.ai.recruiting.blind import Identity, candidate_label, redact
from verve.ai.recruiting.layout import INSTITUTES
from verve.ai.recruiting.parse import ParseOutcome, parse_resume
from verve.ai.recruiting.profile import ResumeContact, ResumeProfile
from verve.ai.recruiting.rubric import RubricCriterion
from verve.ai.recruiting.screen import (
    NO_FACTS,
    SCREEN_PROMPT,
    SCREEN_PROMPT_VERSION,
    CriterionResult,
    ScreeningFlag,
    ScreeningOutcome,
    screen_text,
)
from verve.ai.recruiting.swaps import SwapLists
from verve.core.context import system_context
from verve.core.db import session_clock, transaction, violated_constraint
from verve.core.errors import NotFound
from verve.core.rls import system_role
from verve.core.schemas import UserRef
from verve.core.security import Principal
from verve.jobs.deps import JobDeps
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, load_event, record_event
from verve.modules.identity.users import display_names
from verve.modules.org.cards import full_name
from verve.modules.recruiting.access import application_row, requisition_for
from verve.modules.recruiting.ai_errors import (
    NothingToScreen,
    RubricNotApproved,
    ScreeningInProgress,
)
from verve.modules.recruiting.models import (
    ApplicationRow,
    ApplicationStage,
    CandidateRow,
    JobRubricRow,
    RequisitionRow,
    ResumeGuardCheckRow,
    ResumeProfileRow,
    ResumeProfileStatus,
    ScreeningBatchRow,
    ScreeningBatchStatus,
    ScreeningEvidenceRow,
    ScreeningGuardSource,
    ScreeningRow,
    ScreeningScoreRow,
    ScreeningStatus,
)
from verve.modules.recruiting.resumes import ParseStatus, ResumeRow
from verve.modules.recruiting.rubrics import approved_rubric, criteria_of
from verve.modules.recruiting.screening_schemas import (
    MAX_BATCH,
    EvidenceQuote,
    Screening,
    ScreeningBatch,
    ScreeningCriterion,
    ScreeningCriterionScore,
    ScreeningGuard,
    ScreeningList,
    ScreeningProvenance,
    ScreeningSettings,
    ScreeningSummary,
)

JOB_REASON: Final = "screening"
BATCH_AGGREGATE: Final = "screening_batch"
ACTIVE_INDEX: Final = "uq_screening_batches_requisition_id_active"
SCREENABLE_STAGES: Final = (
    ApplicationStage.APPLIED,
    ApplicationStage.SCREENING,
    ApplicationStage.INTERVIEW,
)
ACTIVE_STATUSES: Final = (ScreeningBatchStatus.QUEUED, ScreeningBatchStatus.RUNNING)
# The guard check's own reasons, beside the heuristics'.
GUARD_SCORE: Final = "guard_score"
GUARD_TRUNCATED: Final = "guard_truncated"
NOT_EXTRACTED: Final = "resume_not_extracted"
CASSETTE_MISS: Final = "CassetteMiss"
# A refusal stops a batch; the applications it did not reach wait for another batch.
REFUSALS: Final = (QuotaExhausted, BudgetExceeded, ProviderUnavailable)
PARSE_FAILED_NOTE: Final = "The resume could not be parsed, so no years were worked out."
FACTS: Final = "Total experience (computed): {years} years"
RATIONALE_MAX: Final = 600
QUOTE_MAX: Final = 400
SIMILARITY_PLACES: Final = Decimal("0.001")
NO_RUBRIC: Final = "Approve this job's rubric before screening its applications."
IN_PROGRESS: Final = "A screening of this job is queued or running; wait for it to finish."
NOTHING: Final = (
    "No application here can be screened: it needs to be applied, in screening or in "
    "interview, with a resume whose text was read."
)
NO_SUCH_SCREENING: Final = "There is no such screening."
NO_SUCH_BATCH: Final = "There is no such screening batch."
NO_SCREENING: Final = "This application has not been screened."
# An application's current screening is its latest done one, else its latest failed one.
CURRENT_FIRST: Final = (
    desc(ScreeningRow.status == ScreeningStatus.DONE),
    ScreeningRow.screened_at.desc(),
    ScreeningRow.id.desc(),
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ScreenedText:
    """The text a screening shows the model.

    Attributes:
        text: The resume's text, redacted in a blind batch.
        sha256: Its hex SHA-256, stored with the screening.
    """

    text: str
    sha256: str


@dataclass(frozen=True, slots=True)
class _Batch:
    """What the job needs of a batch while it screens.

    Attributes:
        id: The batch.
        requisition_id: Its job.
        rubric_id: The rubric revision it screens against.
        rubric_revision: That revision's number.
        criteria: Its criteria, in order.
        blind: Whether it screens redacted text.
        application_ids: The applications, in the order they applied.
    """

    id: uuid.UUID
    requisition_id: uuid.UUID
    rubric_id: uuid.UUID
    rubric_revision: int
    criteria: tuple[RubricCriterion, ...]
    blind: bool
    application_ids: tuple[uuid.UUID, ...]


# Requests


async def request_batch(
    session: AsyncSession,
    principal: Principal,
    requisition_id: uuid.UUID,
    application_ids: list[uuid.UUID] | None,
) -> ScreeningBatchRow:
    """Queue a screening batch for a job.

    Of the applications asked for, those that can be screened now are queued, in the order they
    applied; without a list, every one that can, up to 60.

    Args:
        session: The caller's session.
        principal: Who asks: HR or an admin.
        requisition_id: The job, which needs an approved rubric.
        application_ids: The applications to screen, or None for every eligible one.

    Returns:
        The queued batch.

    Raises:
        NotFound: If the caller does not work on the job.
        RubricNotApproved: If the job has no approved rubric.
        ScreeningInProgress: If a batch of the job is queued or running.
        NothingToScreen: If none of the applications can be screened.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    rubric = await approved_rubric(session, requisition.id)
    if rubric is None:
        raise RubricNotApproved(NO_RUBRIC)
    await _no_active_batch(session, requisition.id)
    chosen = await _chosen(session, requisition.id, application_ids)
    if not chosen:
        raise NothingToScreen(NOTHING)
    batch = ScreeningBatchRow(
        requisition_id=requisition.id,
        rubric_id=rubric.id,
        requested_by=principal.user_id,
        status=ScreeningBatchStatus.QUEUED,
        blind=requisition.blind_screening,
        application_ids=chosen,
        total=len(chosen),
        done=0,
        failed=0,
    )
    await _insert_batch(session, batch)
    await record_event(
        session,
        Topic.SCREENING_REQUESTED,
        Aggregate(BATCH_AGGREGATE, batch.id),
        {"batch_id": batch.id},
    )
    await audit.record(
        session,
        action="screening.requested",
        entity_type="screening_batch",
        entity_id=batch.id,
        after={
            "requisition_id": requisition.id,
            "rubric_id": rubric.id,
            "rubric_revision": rubric.revision,
            "blind": batch.blind,
            "total": batch.total,
        },
    )
    return batch


async def eligible_applications(
    session: AsyncSession, requisition_id: uuid.UUID
) -> list[uuid.UUID]:
    """Return the job's applications that can be screened now, in the order they applied.

    One can be screened while it is applied, in screening or in interview, and its resume's
    text was read.
    """
    rows = await session.scalars(
        select(ApplicationRow.id)
        .join(ResumeRow, ResumeRow.application_id == ApplicationRow.id)
        .where(
            ApplicationRow.requisition_id == requisition_id,
            ApplicationRow.stage.in_(SCREENABLE_STAGES),
            ResumeRow.parse_status == ParseStatus.PARSED,
            func.length(func.btrim(ResumeRow.text)) > 0,
        )
        .order_by(ApplicationRow.applied_at, ApplicationRow.id)
    )
    return list(rows)


async def update_settings(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID, body: ScreeningSettings
) -> ScreeningSettings:
    """Turn blind screening on or off for a job; a change is audited.

    Raises:
        NotFound: If the caller does not work on the job.
    """
    requisition = await requisition_for(session, principal, requisition_id, for_update=True)
    before = requisition.blind_screening
    if before != body.blind_screening:
        requisition.blind_screening = body.blind_screening
        await session.flush()
        await audit.record(
            session,
            action="requisition.blind_screening_changed",
            entity_type="requisition",
            entity_id=requisition.id,
            before={"blind_screening": before},
            after={"blind_screening": requisition.blind_screening},
        )
    return ScreeningSettings(blind_screening=requisition.blind_screening)


async def _no_active_batch(session: AsyncSession, requisition_id: uuid.UUID) -> None:
    active = await session.scalar(
        select(ScreeningBatchRow.id).where(
            ScreeningBatchRow.requisition_id == requisition_id,
            ScreeningBatchRow.status.in_(ACTIVE_STATUSES),
        )
    )
    if active is not None:
        raise ScreeningInProgress(IN_PROGRESS)


async def _chosen(
    session: AsyncSession, requisition_id: uuid.UUID, wanted: Sequence[uuid.UUID] | None
) -> list[uuid.UUID]:
    """Return the eligible applications of those asked for, in the order they applied."""
    eligible = await eligible_applications(session, requisition_id)
    if wanted is None:
        return eligible[:MAX_BATCH]
    asked = set(wanted)
    return [application_id for application_id in eligible if application_id in asked][:MAX_BATCH]


async def _insert_batch(session: AsyncSession, batch: ScreeningBatchRow) -> None:
    """Add a batch; one that another request queued first is a conflict."""
    session.add(batch)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as error:
        if violated_constraint(error) == ACTIVE_INDEX:
            raise ScreeningInProgress(IN_PROGRESS) from error
        raise


# The job


async def run_batch(deps: JobDeps, event_id: uuid.UUID) -> None:
    """Screen the applications of the batch a `screening.requested` event names.

    Args:
        deps: The worker's shared objects; the gateway screens the resumes.
        event_id: The `screening.requested` event.

    A refusal (the quota, the budget or the provider) stops the batch where it is: the refused
    application and every one after it end failed with the refusal's class, without another call,
    so "Screen the rest" queues exactly them.

    Raises:
        CassetteMiss: When a replay has no recording; the batch is failed first.
        Exception: A database outage, for the queue to try again; a retry skips what was
            screened.
    """
    batch = await _start(deps, event_id)
    if batch is None:
        return
    stopped: str | None = None
    for index, application_id in enumerate(batch.application_ids):
        try:
            await _screen_one(deps, batch, application_id)
        except REFUSALS as refusal:
            stopped = type(refusal).__name__
            log.warning("screening_stopped", batch_id=str(batch.id), reason=stopped)
            await _fail_rest(deps, batch, batch.application_ids[index:], stopped)
            break
        except CassetteMiss:
            await _finish(deps, batch.id, CASSETTE_MISS)
            raise
    await _finish(deps, batch.id, stopped)


async def check_resume(
    deps: JobDeps, session: AsyncSession, resume: ResumeRow
) -> ResumeGuardCheckRow:
    """Check a resume's text for instructions aimed at an AI, once per resume version.

    The heuristics read every sentence, and the guard model scores the text's windows; when the
    guard tier has no model, the heuristics judge alone. A later batch reuses the check.

    Raises:
        GatewayError: A refusal of the guard tier other than having no model, or a replay
            without a recording.
    """
    found = await _guard_check(session, resume.id, resume.version)
    if found is not None:
        return found
    text = resume.text or ""
    verdict = screen_untrusted(text)
    threshold = deps.guard_flag_threshold
    guard = await score_text(
        deps.gateway, text, threshold=threshold, budget_class=BudgetClass.BACKGROUND
    )
    flagged_by_model = guard.flagged(threshold)
    row = ResumeGuardCheckRow(
        resume_id=resume.id,
        resume_version=resume.version,
        application_id=resume.application_id,
        flagged=verdict.flagged or flagged_by_model,
        max_score=guard.max_score,
        windows=guard.windows,
        windows_scored=guard.windows_scored,
        reasons=_guard_reasons(verdict.reasons, scored=flagged_by_model, cut=guard.truncated),
        quarantined=[[start, end] for start, end in verdict.spans],
        source=ScreeningGuardSource(guard.source.value),
        guard_model=guard.model,
        threshold=Decimal(str(threshold)),
        checked_at=session_clock(session).now(),
    )
    session.add(row)
    await session.flush()
    return row


async def ensure_profile(
    deps: JobDeps, session: AsyncSession, resume: ResumeRow
) -> ResumeProfileRow:
    """Parse a resume into a profile, once per resume version.

    An answer that does not fit the schema is stored as a failed parse, and the screening goes
    on without the profile's facts.

    Raises:
        GatewayError: A refusal, or a replay without a recording.
    """
    found = await _profile(session, resume.id, resume.version)
    if found is not None:
        return found
    clock = session_clock(session)
    outcome = await parse_resume(
        deps.gateway, resume.text or "", today=clock.today(), budget_class=BudgetClass.BACKGROUND
    )
    call = outcome.call
    row = ResumeProfileRow(
        resume_id=resume.id,
        resume_version=resume.version,
        application_id=resume.application_id,
        status=ResumeProfileStatus.FAILED
        if outcome.profile is None
        else ResumeProfileStatus.PARSED,
        profile=None if outcome.profile is None else outcome.profile.model_dump(mode="json"),
        contact=None if outcome.contact is None else outcome.contact.model_dump(mode="json"),
        total_years=outcome.years.total,
        years_note=_years_note(outcome),
        model=call.model,
        prompt_id=call.prompt_id,
        prompt_version=call.prompt_version,
        request_sha256=call.request_sha256,
        source=call.source,
        error_code=outcome.error_code,
        parsed_at=clock.now(),
    )
    session.add(row)
    await session.flush()
    return row


def text_for(
    raw: str, *, blind: bool, identity: Identity, institutions: Sequence[str]
) -> ScreenedText:
    """Return the text a screening shows the model: the resume's, redacted when blind."""
    if not blind:
        return _plain(raw)
    redacted = redact(raw, identity, institutions)
    return ScreenedText(redacted.text, redacted.sha256)


def _plain(raw: str) -> ScreenedText:
    return ScreenedText(raw, hashlib.sha256(raw.encode("utf-8")).hexdigest())


def identity_of(candidate: CandidateRow, profile: ResumeProfileRow | None) -> Identity:
    """Return who a resume is about: the candidate's names and the name the resume gives."""
    contact = _contact(profile)
    return Identity(
        first_name=candidate.first_name,
        last_name=candidate.last_name,
        preferred_name=None if contact is None else contact.name,
    )


def institutions_of(profile: ResumeProfileRow | None) -> tuple[str, ...]:
    """Return the institutions blind mode hides: the parse's, the seed's and the swap lists'."""
    parsed = _parsed(profile)
    own = () if parsed is None else tuple(entry.institution for entry in parsed.education)
    return own + INSTITUTES + _swap_institutions()


def facts_of(profile: ResumeProfileRow | None) -> str:
    """Return what code worked out for the screening prompt: the total years, if any."""
    if profile is None or profile.total_years is None:
        return NO_FACTS
    return FACTS.format(years=profile.total_years)


async def _start(deps: JobDeps, event_id: uuid.UUID) -> _Batch | None:
    """Mark the event's batch running; `None` when there is nothing left to do."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        event = await load_event(session, event_id)
        if event is None:
            log.info("event_gone", consumer="screen", event_id=str(event_id))
            return None
        batch = await session.get(ScreeningBatchRow, event.aggregate_id, with_for_update=True)
        if batch is None or batch.status not in ACTIVE_STATUSES:
            log.info("screening_batch_already_finished", event_id=str(event_id))
            return None
        if batch.status is ScreeningBatchStatus.QUEUED:
            batch.status = ScreeningBatchStatus.RUNNING
            batch.started_at = session_clock(session).now()
        rubric = (
            await session.execute(select(JobRubricRow).where(JobRubricRow.id == batch.rubric_id))
        ).scalar_one()
        return _Batch(
            id=batch.id,
            requisition_id=batch.requisition_id,
            rubric_id=rubric.id,
            rubric_revision=rubric.revision,
            criteria=tuple(criteria_of(rubric)),
            blind=batch.blind,
            application_ids=tuple(batch.application_ids),
        )


async def _screen_one(deps: JobDeps, batch: _Batch, application_id: uuid.UUID) -> None:
    """Screen one application of the batch in its own transaction, unless it already was."""
    started = time.perf_counter()
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        done = await session.scalar(
            select(ScreeningRow.id).where(
                ScreeningRow.batch_id == batch.id, ScreeningRow.application_id == application_id
            )
        )
        if done is not None:
            return
        application = await session.get(ApplicationRow, application_id)
        resume = await session.scalar(
            select(ResumeRow).where(ResumeRow.application_id == application_id)
        )
        if application is None or resume is None:
            log.warning("screening.item", batch_id=str(batch.id), status="missing")
            return
        row = await _screen(deps, session, batch, application, resume)
        await _count(session, batch.id)
        status, model, cassette = row.status.value, row.model, row.cassette
    # Never the text or the scores: only what the step came to.
    log.info(
        "screening.item",
        batch_id=str(batch.id),
        screening_id=str(row.id),
        status=status,
        model=model,
        cassette=cassette,
        ms=round((time.perf_counter() - started) * 1000),
    )


async def _screen(
    deps: JobDeps,
    session: AsyncSession,
    batch: _Batch,
    application: ApplicationRow,
    resume: ResumeRow,
) -> ScreeningRow:
    """Check, parse and screen one resume, and store the screening with its scores."""
    now = session_clock(session).now()
    if resume.parse_status is not ParseStatus.PARSED or not (resume.text or "").strip():
        row = _row(batch, application, resume, _plain(""), None, now=now)
        return await _store(session, _failed(row, NOT_EXTRACTED, set()), None)
    guard = await check_resume(deps, session, resume)
    profile = await ensure_profile(deps, session, resume)
    candidate = (
        await session.execute(
            select(CandidateRow).where(CandidateRow.id == application.candidate_id)
        )
    ).scalar_one()
    screened = text_for(
        resume.text or "",
        blind=batch.blind,
        identity=identity_of(candidate, profile),
        institutions=institutions_of(profile),
    )
    row = _row(batch, application, resume, screened, profile, now=now)
    flags = _resume_flags(guard, profile)
    try:
        outcome = await screen_text(
            deps.gateway,
            rubric=batch.criteria,
            text=screened.text,
            quarantined=screen_untrusted(screened.text).spans,
            facts=facts_of(profile),
            budget_class=BudgetClass.BACKGROUND,
        )
    except ModelOutputError as error:
        return await _store(session, _failed(row, type(error).__name__, flags), None)
    return await _store(session, _done(row, outcome, flags), outcome)


async def _fail_rest(
    deps: JobDeps, batch: _Batch, application_ids: Sequence[uuid.UUID], error_code: str
) -> None:
    """End the applications a refusal left unscreened as failed, with the refusal's class.

    The model is not asked: the next call would be refused too. Nothing was shown to it, so each
    row records the digest of an empty text.
    """
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        now = session_clock(session).now()
        screened = set(
            await session.scalars(
                select(ScreeningRow.application_id).where(ScreeningRow.batch_id == batch.id)
            )
        )
        for application_id in application_ids:
            if application_id in screened:
                continue
            application = await session.get(ApplicationRow, application_id)
            resume = await session.scalar(
                select(ResumeRow).where(ResumeRow.application_id == application_id)
            )
            if application is None or resume is None:
                continue
            row = _row(batch, application, resume, _plain(""), None, now=now)
            await _store(session, _failed(row, error_code, set()), None)


def _row(  # noqa: PLR0913 - the batch, the application, its resume and what was shown
    batch: _Batch,
    application: ApplicationRow,
    resume: ResumeRow,
    screened: ScreenedText,
    profile: ResumeProfileRow | None,
    *,
    now: datetime,
) -> ScreeningRow:
    """Return a screening row with what every outcome records."""
    return ScreeningRow(
        batch_id=batch.id,
        application_id=application.id,
        requisition_id=batch.requisition_id,
        rubric_id=batch.rubric_id,
        rubric_revision=batch.rubric_revision,
        resume_id=resume.id,
        resume_version=resume.version,
        blind=batch.blind,
        screened_text_sha256=screened.sha256,
        total_years=None if profile is None else profile.total_years,
        prompt_id=SCREEN_PROMPT,
        prompt_version=SCREEN_PROMPT_VERSION,
        screened_at=now,
    )


def _done(row: ScreeningRow, outcome: ScreeningOutcome, flags: set[ScreeningFlag]) -> ScreeningRow:
    call = outcome.call
    row.status = ScreeningStatus.DONE
    row.total = outcome.total
    row.flags = _ordered(flags | outcome.flags)
    row.model = call.model
    row.request_sha256 = call.request_sha256
    row.source = call.source
    row.cassette = call.cassette
    return row


def _failed(row: ScreeningRow, error_code: str, flags: set[ScreeningFlag]) -> ScreeningRow:
    row.status = ScreeningStatus.FAILED
    row.total = None
    row.flags = _ordered(flags)
    row.error_code = error_code
    return row


async def _store(
    session: AsyncSession, row: ScreeningRow, outcome: ScreeningOutcome | None
) -> ScreeningRow:
    """Insert a screening, then its scores and evidence."""
    session.add(row)
    await session.flush()
    if outcome is not None:
        session.add_all(_score_rows(row.id, outcome.criteria))
        session.add_all(_evidence_rows(row.id, outcome.criteria))
        await session.flush()
    return row


def _score_rows(
    screening_id: uuid.UUID, results: Sequence[CriterionResult]
) -> list[ScreeningScoreRow]:
    return [
        ScreeningScoreRow(
            screening_id=screening_id,
            criterion_id=result.criterion_id,
            ordinal=ordinal,
            name=result.name,
            weight=result.weight,
            must_have=result.must_have,
            model_score=result.model_score,
            score=result.score,
            no_evidence=result.no_evidence,
            rationale=result.rationale[:RATIONALE_MAX],
        )
        for ordinal, result in enumerate(results, start=1)
    ]


def _evidence_rows(
    screening_id: uuid.UUID, results: Sequence[CriterionResult]
) -> list[ScreeningEvidenceRow]:
    return [
        ScreeningEvidenceRow(
            screening_id=screening_id,
            criterion_id=result.criterion_id,
            ordinal=ordinal,
            quote=quoted.quote[:QUOTE_MAX],
            verified=quoted.check.verified,
            match=quoted.check.match,
            similarity=_similarity(quoted.check.similarity),
            span_start=None if quoted.check.span is None else quoted.check.span[0],
            span_end=None if quoted.check.span is None else quoted.check.span[1],
            rejected_because=quoted.check.rejected_because,
        )
        for result in results
        for ordinal, quoted in enumerate(result.quotes, start=1)
    ]


def _similarity(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(value)).quantize(SIMILARITY_PLACES)


async def _count(session: AsyncSession, batch_id: uuid.UUID) -> ScreeningBatchRow:
    """Set the batch's progress from its screenings, so a restart counts each once."""
    batch = (
        await session.execute(
            select(ScreeningBatchRow).where(ScreeningBatchRow.id == batch_id).with_for_update()
        )
    ).scalar_one()
    rows = await session.execute(
        select(ScreeningRow.status, func.count())
        .where(ScreeningRow.batch_id == batch_id)
        .group_by(ScreeningRow.status)
    )
    # The rows, not the result: a result has keys of its own, and dict() would read those.
    counts = dict(rows.all())
    batch.done = counts.get(ScreeningStatus.DONE, 0)
    batch.failed = counts.get(ScreeningStatus.FAILED, 0)
    return batch


async def _finish(deps: JobDeps, batch_id: uuid.UUID, error_code: str | None) -> None:
    """Close the batch: done when every application was screened, failed when none was."""
    async with transaction(deps.sessions, system_context(JOB_REASON)) as session:
        batch = await _count(session, batch_id)
        if batch.status not in ACTIVE_STATUSES:
            return
        before = batch.status
        if batch.done == batch.total:
            batch.status = ScreeningBatchStatus.DONE
        elif batch.done == 0:
            batch.status = ScreeningBatchStatus.FAILED
        else:
            batch.status = ScreeningBatchStatus.PARTIAL
        batch.error_code = error_code
        batch.finished_at = session_clock(session).now()
        await audit.record(
            session,
            action="screening.finished",
            entity_type="screening_batch",
            entity_id=batch.id,
            before={"status": before},
            after={
                "status": batch.status,
                "done": batch.done,
                "failed": batch.failed,
                "total": batch.total,
                "error_code": error_code,
            },
        )
        status = batch.status.value
    log.info("screening_batch_finished", batch_id=str(batch_id), status=status)


def _guard_reasons(found: Iterable[UntrustedReason], *, scored: bool, cut: bool) -> list[str]:
    """Return the check's reasons: the heuristics', then whether the guard flagged or stopped."""
    reasons = [reason.value for reason in found]
    if scored:
        reasons.append(GUARD_SCORE)
    if cut:
        reasons.append(GUARD_TRUNCATED)
    return reasons


def _resume_flags(guard: ResumeGuardCheckRow, profile: ResumeProfileRow) -> set[ScreeningFlag]:
    """Return the flags the resume's check and parse give its screening."""
    flags: set[ScreeningFlag] = set()
    if guard.flagged:
        flags.add(ScreeningFlag.INJECTION_SUSPECTED)
    if GUARD_TRUNCATED in guard.reasons:
        flags.add(ScreeningFlag.GUARD_TRUNCATED)
    if profile.status is ResumeProfileStatus.FAILED:
        flags.add(ScreeningFlag.PARSE_FAILED)
    return flags


def _ordered(flags: Iterable[ScreeningFlag]) -> list[str]:
    chosen = set(flags)
    return [flag.value for flag in ScreeningFlag if flag in chosen]


def _years_note(outcome: ParseOutcome) -> str | None:
    """Return why the years are missing or partial, if they are."""
    if outcome.profile is None:
        return PARSE_FAILED_NOTE
    years = outcome.years
    if years.note is not None:
        return years.note
    if years.skipped:
        return f"Roles left out for want of usable dates: {years.skipped}."
    return None


async def _guard_check(
    session: AsyncSession, resume_id: uuid.UUID, version: int
) -> ResumeGuardCheckRow | None:
    found: ResumeGuardCheckRow | None = await session.scalar(
        select(ResumeGuardCheckRow).where(
            ResumeGuardCheckRow.resume_id == resume_id,
            ResumeGuardCheckRow.resume_version == version,
        )
    )
    return found


async def _profile(
    session: AsyncSession, resume_id: uuid.UUID, version: int
) -> ResumeProfileRow | None:
    found: ResumeProfileRow | None = await session.scalar(
        select(ResumeProfileRow).where(
            ResumeProfileRow.resume_id == resume_id,
            ResumeProfileRow.resume_version == version,
        )
    )
    return found


def _contact(profile: ResumeProfileRow | None) -> ResumeContact | None:
    if profile is None or profile.contact is None:
        return None
    return ResumeContact.model_validate(profile.contact)


def _parsed(profile: ResumeProfileRow | None) -> ResumeProfile | None:
    if profile is None or profile.profile is None:
        return None
    return ResumeProfile.model_validate(profile.profile)


@cache
def _swap_institutions() -> tuple[str, ...]:
    """Return the swap lists' institutions, read once."""
    institutions = SwapLists.load().institutions
    return institutions.tier_a + institutions.tier_b


# Reads


async def list_for_requisition(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID
) -> ScreeningList:
    """Return a job's current screenings, ranked, with its latest batch.

    The ranking is by total, highest first, then fewer flags, then who applied first; failed
    screenings come last.

    Raises:
        NotFound: If the caller does not work on the job.
    """
    requisition = await requisition_for(session, principal, requisition_id)
    rows = list(
        await session.scalars(
            select(ScreeningRow)
            .where(ScreeningRow.requisition_id == requisition.id)
            .ext(distinct_on(ScreeningRow.application_id))
            .order_by(ScreeningRow.application_id, *CURRENT_FIRST)
        )
    )
    ids = [row.application_id for row in rows]
    applications = {
        row.id: row
        for row in await session.scalars(select(ApplicationRow).where(ApplicationRow.id.in_(ids)))
    }
    who = await applicants(session, requisition)
    scores = await _scores(session, [row.id for row in rows])
    items = [
        _summary(row, applications[row.application_id], who, scores.get(row.id, []))
        for row in rows
        if row.application_id in applications
    ]
    items.sort(key=_rank)
    latest = await session.scalar(
        select(ScreeningBatchRow)
        .where(ScreeningBatchRow.requisition_id == requisition.id)
        .order_by(ScreeningBatchRow.created_at.desc(), ScreeningBatchRow.id.desc())
        .limit(1)
    )
    eligible = await eligible_applications(session, requisition.id)
    return ScreeningList(
        batch=None if latest is None else await to_batch(session, latest),
        blind=requisition.blind_screening,
        eligible=min(len(eligible), MAX_BATCH),
        items=items,
    )


async def get_batch(
    session: AsyncSession, principal: Principal, batch_id: uuid.UUID
) -> ScreeningBatch:
    """Return a screening batch and its progress.

    Raises:
        NotFound: If there is no such batch, or the caller does not work on its job.
    """
    row = await session.get(ScreeningBatchRow, batch_id)
    if row is None:
        raise NotFound(NO_SUCH_BATCH)
    await _job_of(session, principal, row.requisition_id, NO_SUCH_BATCH)
    return await to_batch(session, row)


async def get(session: AsyncSession, principal: Principal, screening_id: uuid.UUID) -> Screening:
    """Return one screening, its screened text checked against the stored digest.

    Raises:
        NotFound: If there is no such screening, or the caller does not work on its job.
    """
    row = await session.get(ScreeningRow, screening_id)
    if row is None:
        raise NotFound(NO_SUCH_SCREENING)
    requisition = await _job_of(session, principal, row.requisition_id, NO_SUCH_SCREENING)
    return await to_screening(session, row, requisition)


async def latest_for_application(
    session: AsyncSession, principal: Principal, application_id: uuid.UUID
) -> Screening:
    """Return an application's current screening: its latest done one, else its latest failed.

    Raises:
        NotFound: If the application has no screening the caller may see.
    """
    try:
        application = await application_row(session, application_id)
    except NotFound as missing:
        raise NotFound(NO_SCREENING) from missing
    requisition = await _job_of(session, principal, application.requisition_id, NO_SCREENING)
    row = await session.scalar(
        select(ScreeningRow)
        .where(ScreeningRow.application_id == application.id)
        .order_by(*CURRENT_FIRST)
        .limit(1)
    )
    if row is None:
        raise NotFound(NO_SCREENING)
    return await to_screening(session, row, requisition)


async def applicants(session: AsyncSession, requisition: RequisitionRow) -> dict[uuid.UUID, str]:
    """Return how the job's reads name each application's candidate.

    A blind job names each by its label, "Candidate 07": its place among the job's applications
    by application time. The labels count every application of the job, read as the system, so
    everyone who reads the job sees the same label for the same applicant; only the label is
    read. Any other job names each candidate.
    """
    if requisition.blind_screening:
        async with system_role(session):
            ordered = list(
                await session.scalars(
                    select(ApplicationRow.id)
                    .where(ApplicationRow.requisition_id == requisition.id)
                    .order_by(ApplicationRow.applied_at, ApplicationRow.id)
                )
            )
        return {
            application_id: candidate_label(ordinal)
            for ordinal, application_id in enumerate(ordered, start=1)
        }
    rows = await session.execute(
        select(ApplicationRow.id, CandidateRow.first_name, CandidateRow.last_name)
        .join(CandidateRow, CandidateRow.id == ApplicationRow.candidate_id)
        .where(ApplicationRow.requisition_id == requisition.id)
    )
    return {application_id: full_name(first, last) for application_id, first, last in rows}


async def to_batch(session: AsyncSession, row: ScreeningBatchRow) -> ScreeningBatch:
    """Return a batch as the API shows it, naming who asked.

    Users are private to themselves and to admins, so the name is read as the system: the
    caller already sees the batch that names them, and a name is all that is read.
    """
    async with system_role(session):
        names = await display_names(session, {row.requested_by})
    return ScreeningBatch(
        id=row.id,
        requisition_id=row.requisition_id,
        rubric_id=row.rubric_id,
        status=row.status,
        blind=row.blind,
        total=row.total,
        done=row.done,
        failed=row.failed,
        requested_by=UserRef(id=row.requested_by, name=names.get(row.requested_by, "")),
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error_code=row.error_code,
    )


async def to_screening(
    session: AsyncSession, row: ScreeningRow, requisition: RequisitionRow
) -> Screening:
    """Return a screening as the API shows it, with blind mode as the job has it now."""
    hidden = requisition.blind_screening
    candidate = (
        await session.execute(
            select(CandidateRow)
            .join(ApplicationRow, ApplicationRow.candidate_id == CandidateRow.id)
            .where(ApplicationRow.id == row.application_id)
        )
    ).scalar_one()
    profile = await _profile(session, row.resume_id, row.resume_version)
    identity, institutions = identity_of(candidate, profile), institutions_of(profile)
    screened = text_for(
        await _raw_text(session, row),
        blind=row.blind,
        identity=identity,
        institutions=institutions,
    )
    # A screening made before the job turned blind saw the names: cover them for this read.
    cover = (
        partial(_covered, identity=identity, institutions=institutions)
        if hidden and not row.blind
        else None
    )
    shown = screened.text if cover is None else cover(screened.text)
    name = full_name(candidate.first_name, candidate.last_name)
    if hidden:
        name = (await applicants(session, requisition)).get(row.application_id, "")
    return Screening(
        id=row.id,
        batch_id=row.batch_id,
        application_id=row.application_id,
        requisition_id=row.requisition_id,
        candidate=name,
        blind=row.blind,
        status=row.status,
        total=row.total,
        flags=[ScreeningFlag(flag) for flag in row.flags],
        rubric_id=row.rubric_id,
        rubric_revision=row.rubric_revision,
        criteria=await _criteria(session, row.id, cover),
        screened_text=shown,
        screened_text_matches=screened.sha256 == row.screened_text_sha256,
        guard=_guard(await _guard_check(session, row.resume_id, row.resume_version), shown),
        total_years=row.total_years,
        years_note=None if profile is None else profile.years_note,
        resume_id=None if hidden else row.resume_id,
        provenance=ScreeningProvenance(
            model=row.model,
            prompt_id=row.prompt_id,
            prompt_version=row.prompt_version,
            request_sha256=row.request_sha256,
            source=row.source,
        ),
        screened_at=row.screened_at,
        error_code=row.error_code,
    )


async def _job_of(
    session: AsyncSession, principal: Principal, requisition_id: uuid.UUID, missing: str
) -> RequisitionRow:
    """Return the job of a record the caller reads; one they do not work on is `missing`."""
    try:
        return await requisition_for(session, principal, requisition_id)
    except NotFound as hidden:
        raise NotFound(missing) from hidden


async def _raw_text(session: AsyncSession, row: ScreeningRow) -> str:
    """Return the resume's text now; a screening of a resume without text saw none."""
    if row.error_code == NOT_EXTRACTED:
        return ""
    text = await session.scalar(select(ResumeRow.text).where(ResumeRow.id == row.resume_id))
    return text or ""


def _covered(text: str, *, identity: Identity, institutions: Sequence[str]) -> str:
    return redact(text, identity, institutions).text


async def _scores(
    session: AsyncSession, screening_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[ScreeningCriterionScore]]:
    found: dict[uuid.UUID, list[ScreeningCriterionScore]] = {}
    if not screening_ids:
        return found
    rows = await session.scalars(
        select(ScreeningScoreRow)
        .where(ScreeningScoreRow.screening_id.in_(screening_ids))
        .order_by(ScreeningScoreRow.screening_id, ScreeningScoreRow.ordinal)
    )
    for score in rows:
        found.setdefault(score.screening_id, []).append(
            ScreeningCriterionScore(
                criterion_id=score.criterion_id, score=score.score, no_evidence=score.no_evidence
            )
        )
    return found


def _summary(
    row: ScreeningRow,
    application: ApplicationRow,
    who: Mapping[uuid.UUID, str],
    scores: list[ScreeningCriterionScore],
) -> ScreeningSummary:
    return ScreeningSummary(
        id=row.id,
        application_id=row.application_id,
        candidate=who.get(row.application_id, ""),
        stage=application.stage,
        applied_at=application.applied_at,
        status=row.status,
        total=row.total,
        flags=[ScreeningFlag(flag) for flag in row.flags],
        scores=scores,
        source=row.source,
        screened_at=row.screened_at,
    )


def _rank(item: ScreeningSummary) -> tuple[bool, Decimal, int, datetime, str]:
    """Order by total, highest first, then fewer flags, then who applied first."""
    total = item.total if item.total is not None else Decimal(0)
    return (item.total is None, -total, len(item.flags), item.applied_at, str(item.application_id))


async def _criteria(
    session: AsyncSession, screening_id: uuid.UUID, cover: Callable[[str], str] | None
) -> list[ScreeningCriterion]:
    """Return a screening's criteria with their quotes, covered when the read hides names."""
    quotes: dict[str, list[EvidenceQuote]] = {}
    for item in await session.scalars(
        select(ScreeningEvidenceRow)
        .where(ScreeningEvidenceRow.screening_id == screening_id)
        .order_by(ScreeningEvidenceRow.criterion_id, ScreeningEvidenceRow.ordinal)
    ):
        quotes.setdefault(item.criterion_id, []).append(_quote(item, cover))
    scores = await session.scalars(
        select(ScreeningScoreRow)
        .where(ScreeningScoreRow.screening_id == screening_id)
        .order_by(ScreeningScoreRow.ordinal)
    )
    return [
        ScreeningCriterion(
            criterion_id=score.criterion_id,
            name=score.name,
            weight=score.weight,
            must_have=score.must_have,
            model_score=score.model_score,
            score=score.score,
            no_evidence=score.no_evidence,
            rationale=score.rationale if cover is None else cover(score.rationale),
            evidence=quotes.get(score.criterion_id, []),
        )
        for score in scores
    ]


def _quote(row: ScreeningEvidenceRow, cover: Callable[[str], str] | None) -> EvidenceQuote:
    """Return a quote; a covered one has no span, since its spans are in the text it saw."""
    return EvidenceQuote(
        ordinal=row.ordinal,
        quote=row.quote if cover is None else cover(row.quote),
        verified=row.verified,
        match=row.match,
        similarity=None if row.similarity is None else float(row.similarity),
        span_start=row.span_start if cover is None else None,
        span_end=row.span_end if cover is None else None,
        rejected_because=row.rejected_because,
    )


def _guard(row: ResumeGuardCheckRow | None, shown: str) -> ScreeningGuard | None:
    """Return the resume's check, its quarantined spans found again in the text shown."""
    if row is None:
        return None
    return ScreeningGuard(
        flagged=row.flagged,
        max_score=row.max_score,
        reasons=list(row.reasons),
        quarantined=list(screen_untrusted(shown).spans),
        source=row.source,
        threshold=row.threshold,
        windows=row.windows,
        windows_scored=row.windows_scored,
    )
