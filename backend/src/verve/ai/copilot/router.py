"""Routes of the assistant: conversations, runs, their event streams, decisions and replays.

Every route is for a signed-in person; the tools carry the permissions. Another person's
conversation or run answers 404 (an admin reads runs, but never decides, deletes or resumes
them). `GET /copilot/runs/{run_id}/events` is a server-sent event stream of `RunEvent`s that
resumes from `Last-Event-ID`. Starting runs is limited to 20 and replays to 5 per person in 10
minutes (429 with `Retry-After`, before anything is created). A route that queues a run tells
the process's supervisor once the response is sent, after the run is committed. Starting,
resuming and replaying a run each hold a place of the AI bulkhead while they are served.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from verve.ai.copilot import actions, inspector, runs, threads
from verve.ai.copilot.runs import Copilot, CopilotDep
from verve.ai.copilot.schemas import (
    CopilotRunSummary,
    DecisionBatch,
    ReplayRequest,
    Run,
    RunCreate,
    RunDetail,
    RunEvent,
    RunFeedback,
    RunFeedbackIn,
    RunStatus,
    Suggestions,
    Thread,
    ThreadStarted,
    ThreadSummary,
)
from verve.ai.copilot.state import PAGE_PATTERN, RunOutcome
from verve.ai.copilot.stream import stream_events
from verve.ai.copilot.suggestions import suggestions_for
from verve.core.bulkhead import AiKind, ai_slot
from verve.core.context import ContextDep, CurrentPrincipal
from verve.core.db import SessionDep, SessionFactoryDep
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.ratelimit import Limit, RateLimiterDep

RUN_LIMIT: Final = 20
REPLAY_LIMIT: Final = 5
LIMIT_WINDOW: Final = timedelta(minutes=10)

router = APIRouter(prefix="/copilot", tags=["copilot"])


async def _runs_allowed(principal: CurrentPrincipal, limiter: RateLimiterDep) -> None:
    """Count a new run against the asker's limit; 429 before anything is created."""
    await limiter.check(Limit("copilot:runs:user", str(principal.user_id), RUN_LIMIT, LIMIT_WINDOW))


async def _replays_allowed(principal: CurrentPrincipal, limiter: RateLimiterDep) -> None:
    """Count a replay against the viewer's limit; 429 before anything is created."""
    await limiter.check(
        Limit("copilot:replays:user", str(principal.user_id), REPLAY_LIMIT, LIMIT_WINDOW)
    )


@dataclass(frozen=True, slots=True)
class RunRef:
    """A run the caller may read.

    Attributes:
        id: The run.
        user_id: Its asker.
    """

    id: uuid.UUID
    user_id: uuid.UUID


async def _own_thread(
    thread_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> uuid.UUID:
    """The caller's conversation; 404 for anyone else's."""
    await threads.own_thread(session, principal, thread_id)
    return thread_id


async def _streamed_run(
    run_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep
) -> RunRef:
    """A run the caller may read: their own, or any for an admin; 404 otherwise."""
    run = await inspector.visible_run(session, principal, run_id)
    return RunRef(id=run.id, user_id=run.user_id)


async def _visible_run(run: Annotated[RunRef, Depends(_streamed_run)]) -> uuid.UUID:
    """The id of a run the caller may read."""
    return run.id


OwnThread = Annotated[uuid.UUID, Depends(_own_thread)]
VisibleRun = Annotated[uuid.UUID, Depends(_visible_run)]
StreamedRun = Annotated[RunRef, Depends(_streamed_run)]


async def _nudge(copilot: Copilot) -> None:
    """Tell the supervisor a run is queued, once the response (and its commit) is done."""
    copilot.supervisor.nudge()


# Conversations


@router.post(
    "/threads",
    name="start_thread",
    status_code=HTTPStatus.CREATED,
    response_model=ThreadStarted,
    dependencies=[Depends(_runs_allowed), ai_slot(AiKind.COPILOT)],
)
async def start_thread(  # noqa: PLR0913, PLR0917 - one per dependency
    body: RunCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    idempotency: IdempotencyDep,
    copilot: CopilotDep,
    background: BackgroundTasks,
) -> ThreadStarted | JSONResponse:
    """Start a conversation with a first message; its first run is queued.

    At most 20 runs in 10 minutes (429 with `Retry-After`). Send `Idempotency-Key` to retry safely.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    started = await runs.start_thread(
        session, principal, body, max_active_runs=copilot.deps.max_active_runs
    )
    await idempotency.save(session, HTTPStatus.CREATED, started)
    background.add_task(_nudge, copilot)
    return started


@router.get("/threads", name="list_threads")
async def list_threads(
    principal: CurrentPrincipal,
    session: SessionDep,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[ThreadSummary]:
    """Return your conversations, newest first."""
    items, next_cursor = await threads.list_threads(session, principal, cursor=cursor, limit=limit)
    return Page[ThreadSummary](items=items, next_cursor=next_cursor)


@router.get("/threads/{thread_id}", name="get_thread")
async def get_thread(
    thread_id: OwnThread, principal: CurrentPrincipal, session: SessionDep
) -> Thread:
    """Return one of your conversations with its messages and runs; 404 for anyone else's."""
    return await threads.thread_body(session, principal, thread_id)


@router.delete("/threads/{thread_id}", name="delete_thread", status_code=HTTPStatus.NO_CONTENT)
async def delete_thread(
    thread_id: OwnThread, principal: CurrentPrincipal, session: SessionDep
) -> None:
    """Delete one of your conversations with its runs; an open run is cancelled first."""
    await threads.delete_thread(session, principal, thread_id)


@router.post(
    "/threads/{thread_id}/runs",
    name="start_run",
    status_code=HTTPStatus.ACCEPTED,
    response_model=Run,
    dependencies=[Depends(_runs_allowed), ai_slot(AiKind.COPILOT)],
)
async def start_run(  # noqa: PLR0913, PLR0917 - one per dependency
    thread_id: OwnThread,
    body: RunCreate,
    principal: CurrentPrincipal,
    session: SessionDep,
    idempotency: IdempotencyDep,
    copilot: CopilotDep,
    background: BackgroundTasks,
) -> Run | JSONResponse:
    """Send a follow-up message in one of your conversations; its run is queued.

    409 `run-active` while the conversation has an open run. At most 20 runs in 10 minutes.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    run = await runs.start_run(
        session, principal, thread_id, body, max_active_runs=copilot.deps.max_active_runs
    )
    await idempotency.save(session, HTTPStatus.ACCEPTED, run)
    background.add_task(_nudge, copilot)
    return run


# Runs


@router.get("/runs", name="list_runs")
async def list_runs(  # noqa: PLR0913, PLR0917 - one parameter per query parameter
    principal: CurrentPrincipal,
    session: SessionDep,
    status: Annotated[RunStatus | None, Query(description="Only runs in this status.")] = None,
    outcome: Annotated[RunOutcome | None, Query(description="Only runs that ended so.")] = None,
    user_id: Annotated[
        uuid.UUID | None, Query(description="Only this person's runs (admins only).")
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[CopilotRunSummary]:
    """Return your runs, newest first; an admin gets everyone's, or one person's by `user_id`.

    403 for `user_id` from anyone but an admin.
    """
    items, next_cursor = await runs.list_runs(
        session,
        principal,
        status=status,
        outcome=outcome,
        user_id=user_id,
        cursor=cursor,
        limit=limit,
    )
    return Page[CopilotRunSummary](items=items, next_cursor=next_cursor)


@router.get("/runs/{run_id}", name="get_run")
async def get_run(
    run_id: VisibleRun, principal: CurrentPrincipal, session: SessionDep, copilot: CopilotDep
) -> RunDetail:
    """Return a run with its steps, checkpoints and feedback (pay details hidden from others)."""
    return await inspector.run_detail(session, principal, run_id, deps=copilot.deps)


@router.get(
    "/runs/{run_id}/events",
    name="stream_run_events",
    response_class=EventSourceResponse,
    responses={
        200: {
            "model": RunEvent,
            "description": "The run's events, in order, from the one after `Last-Event-ID`.",
        }
    },
)
async def stream_run_events(  # noqa: PLR0913, PLR0917 - one per dependency, query, header
    run_id: StreamedRun,
    context: ContextDep,
    sessions: SessionFactoryDep,
    copilot: CopilotDep,
    after: Annotated[int, Query(ge=0, description="Start after this event.")] = 0,
    last_event_id: Annotated[
        int | None, Header(alias="Last-Event-ID", ge=0, description="The last event you have.")
    ] = None,
) -> AsyncIterator[ServerSentEvent]:
    """Stream a run's events from the one after `Last-Event-ID` (or `after`).

    The stream stays open while the run waits for decisions, and ends after the run's last
    event or after ten minutes; reconnect with `Last-Event-ID` to go on.
    """
    deps = copilot.deps
    events = stream_events(
        sessions,
        context,
        deps.events,
        run_id.id,
        after=last_event_id if last_event_id is not None else after,
        asker_id=run_id.user_id,
        broker=deps.broker,
        ticker=deps.ticker,
    )
    async for event in events:
        yield event


@router.post("/runs/{run_id}/decisions", name="decide_run_actions")
async def decide_run_actions(  # noqa: PLR0913, PLR0917 - one per dependency
    run_id: VisibleRun,
    body: DecisionBatch,
    principal: CurrentPrincipal,
    session: SessionDep,
    copilot: CopilotDep,
    background: BackgroundTasks,
) -> Run:
    """Approve, edit or reject every proposed action of your run in one batch; the run resumes.

    409 `run-not-waiting`, `action-decided` or `preview-changed`; 422 `action-args-invalid`.
    """
    decided = await actions.decide_actions(
        session, principal, run_id, body.decisions, deps=copilot.deps
    )
    background.add_task(_nudge, copilot)
    return decided


@router.post("/runs/{run_id}/cancel", name="cancel_run")
async def cancel_run(run_id: VisibleRun, principal: CurrentPrincipal, session: SessionDep) -> Run:
    """Cancel your run; 409 `run-finished` once it has ended."""
    return await runs.cancel_run(session, principal, run_id)


@router.post(
    "/runs/{run_id}/resume",
    name="resume_run",
    status_code=HTTPStatus.ACCEPTED,
    dependencies=[ai_slot(AiKind.COPILOT)],
)
async def resume_run(
    run_id: VisibleRun,
    principal: CurrentPrincipal,
    session: SessionDep,
    copilot: CopilotDep,
    background: BackgroundTasks,
) -> Run:
    """Resume your interrupted run from its last checkpoint; 409 `run-not-interrupted` otherwise."""
    resumed = await runs.resume_run(
        session, principal, run_id, max_active_runs=copilot.deps.max_active_runs
    )
    background.add_task(_nudge, copilot)
    return resumed


@router.post(
    "/runs/{run_id}/replay",
    name="replay_run",
    status_code=HTTPStatus.ACCEPTED,
    dependencies=[Depends(_replays_allowed), ai_slot(AiKind.COPILOT)],
)
async def replay_run(  # noqa: PLR0913, PLR0917 - one per dependency
    run_id: VisibleRun,
    body: ReplayRequest,
    principal: CurrentPrincipal,
    session: SessionDep,
    copilot: CopilotDep,
    background: BackgroundTasks,
) -> Run:
    """Replay a run from one of its checkpoints, in a new conversation; nothing is executed.

    422 for a checkpoint the run does not have. At most 5 replays in 10 minutes (429 with
    `Retry-After`).
    """
    replay = await inspector.fork_for_replay(
        session, principal, run_id, body.checkpoint_id, deps=copilot.deps
    )
    background.add_task(_nudge, copilot)
    return replay


@router.post("/runs/{run_id}/feedback", name="give_run_feedback")
async def give_run_feedback(
    run_id: VisibleRun, body: RunFeedbackIn, principal: CurrentPrincipal, session: SessionDep
) -> RunFeedback:
    """Say whether your finished run helped, replacing earlier feedback; 409 `run-active` before."""
    return await runs.give_feedback(session, principal, run_id, body)


@router.get("/suggestions", name="list_suggestions")
async def list_suggestions(
    principal: CurrentPrincipal,
    page: Annotated[
        str | None,
        Query(pattern=PAGE_PATTERN, max_length=200, description="The page you are on."),
    ] = None,
) -> Suggestions:
    """Return up to four prompts to start a conversation with, for your role and page."""
    return suggestions_for(principal.role, page)
