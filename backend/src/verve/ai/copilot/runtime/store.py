"""Where a run's checkpoints are kept, so a run resumes, is inspected and is replayed.

With LangGraph the checkpoints are the saver's rows in schema `langgraph` (migration 0026),
written by the saver on a connection pool of its own: `thread_id` is the run's id, and the pool
carries no request context, so the API checks that the caller may read a run before it reads the
run's checkpoints. This module is the only one that opens that pool. `saver` hands the saver to
the runtime once `open()` has opened the pool; the other methods read and copy checkpoints for
the Inspector and for replays. `NullCheckpointStore` keeps nothing: a run then cannot resume
after a restart.

Deleting a conversation removes its runs through foreign keys, but no foreign key reaches the
saver's tables, so `delete_checkpoints` removes a run's checkpoints by `thread_id`.
"""

import copy
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Final, Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointMetadata, CheckpointTuple
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.runtime.base import CheckpointView
from verve.core.db import libpq_url

POOL_MIN_SIZE: Final = 0
POOL_MAX_SIZE: Final = 4
# The saver names its tables without a schema.
SEARCH_PATH: Final = "-c search_path=langgraph"
SAVER_TABLES: Final = (
    "langgraph.checkpoint_writes",
    "langgraph.checkpoint_blobs",
    "langgraph.checkpoints",
)
# The channel a step's fan-out tasks wait in, and the prefix of the channels that start a node.
TASKS_CHANNEL: Final = "__pregel_tasks"
BRANCH_PREFIX: Final = "branch:to:"
START_NODE: Final = "__start__"
INPUT_NODE: Final = "__input__"
# The checkpoint before the first step holds the input; the one after it, the start.
NODE_NAMES: Final = {START_NODE: "start", INPUT_NODE: "input"}
# A replay's first checkpoint is a copy, written by no step.
FORK_SOURCE: Final = "fork"
# Where the run's own state sits in the graph's channels (`runtime/langgraph.py`).
STATE_CHANNEL: Final = "state"


class CheckpointNotFound(LookupError):
    """The run has no checkpoint with that id."""


class CheckpointStore(Protocol):
    """The checkpoints of every run."""

    @property
    def saver(self) -> BaseCheckpointSaver[str] | None:
        """The LangGraph saver the runtime checkpoints through; `None` keeps no checkpoint.

        Raises:
            RuntimeError: If the store has a saver but was not opened.
        """

    async def open(self) -> None:
        """Open the store's connections; nothing happens when they are open already."""

    async def latest(self, run_id: uuid.UUID) -> CheckpointView | None:
        """Return the run's last checkpoint, if any."""

    async def history(self, run_id: uuid.UUID) -> list[CheckpointView]:
        """Return the run's checkpoints, oldest first."""

    async def fork(self, run_id: uuid.UUID, checkpoint_id: str, new_run_id: uuid.UUID) -> None:
        """Copy one of a run's checkpoints to a new run, which a replay runs on from.

        Raises:
            CheckpointNotFound: If the run has no such checkpoint.
        """

    async def aclose(self) -> None:
        """Close the store's connections."""


class NullCheckpointStore:
    """A store that keeps nothing: runs go from start to end without checkpoints."""

    @property
    def saver(self) -> BaseCheckpointSaver[str] | None:
        """No saver: the runtime checkpoints nothing."""
        return None

    async def open(self) -> None:
        """Nothing to open."""

    async def latest(self, run_id: uuid.UUID) -> CheckpointView | None:
        """Return nothing: no checkpoint is kept."""
        del run_id
        return None

    async def history(self, run_id: uuid.UUID) -> list[CheckpointView]:
        """Return no checkpoint."""
        del run_id
        return []

    async def fork(self, run_id: uuid.UUID, checkpoint_id: str, new_run_id: uuid.UUID) -> None:
        """Nothing to copy: no run has a checkpoint.

        Raises:
            CheckpointNotFound: Always.
        """
        del new_run_id
        raise CheckpointNotFound(f"Run {run_id} has no checkpoint {checkpoint_id}.")

    async def aclose(self) -> None:
        """Nothing to close."""


class PostgresCheckpointStore:
    """The saver's checkpoints in schema `langgraph`, on a pool of their own.

    The pool (at most 4 connections, none kept idle) runs in autocommit, without prepared
    statements (a pooled server may sit in front), with rows as dicts and `search_path` set to
    `langgraph`, as the saver expects.

    Args:
        url: The app role's database URL (the direct one, when there is one).
    """

    def __init__(self, url: str) -> None:
        self._pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
            libpq_url(url),
            min_size=POOL_MIN_SIZE,
            max_size=POOL_MAX_SIZE,
            open=False,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
                "options": SEARCH_PATH,
            },
            name="checkpoints",
        )
        self._saver: AsyncPostgresSaver | None = None

    @property
    def saver(self) -> BaseCheckpointSaver[str]:
        """The saver on the store's pool.

        Raises:
            RuntimeError: If the store was not opened.
        """
        if self._saver is None:
            raise RuntimeError("Open the checkpoint store before running a graph on it.")
        return self._saver

    async def open(self) -> None:
        """Open the pool and make the saver; nothing happens the second time."""
        if self._saver is None:
            await self._pool.open()
            # The saver keeps the running event loop, so it is made here rather than at start.
            self._saver = AsyncPostgresSaver(self._pool)

    async def latest(self, run_id: uuid.UUID) -> CheckpointView | None:
        """Return the run's last checkpoint, if any."""
        views = await self.history(run_id)
        return views[-1] if views else None

    async def history(self, run_id: uuid.UUID) -> list[CheckpointView]:
        """Return the run's checkpoints, oldest first, each with the step it follows.

        As the runtime lists them: LangGraph's first checkpoint (the input before it is applied,
        step -1) is left out, so the first is the run's input.
        """
        tuples = await self._tuples(run_id)
        views = []
        previous: Mapping[str, Any] = {}
        for item in tuples:
            seen: Mapping[str, Any] = item.checkpoint["versions_seen"]
            view = view_of(item, previous)
            if view.step >= 0:
                views.append(view)
            previous = seen
        return views

    async def fork(self, run_id: uuid.UUID, checkpoint_id: str, new_run_id: uuid.UUID) -> None:
        """Copy a checkpoint of a run to a new run, as that run's first.

        The copy's state names the new run and is marked a replay, so nothing it proposes is
        ever staged; the source's pending writes are not copied, so the replay runs every step
        after the checkpoint again.

        Raises:
            CheckpointNotFound: If the run has no such checkpoint.
        """
        await self.open()
        saver = self.saver
        source = await saver.aget_tuple(_config(run_id, checkpoint_id))
        if source is None:
            raise CheckpointNotFound(f"Run {run_id} has no checkpoint {checkpoint_id}.")
        checkpoint = copy.deepcopy(source.checkpoint)
        state = checkpoint["channel_values"].get(STATE_CHANNEL)
        if isinstance(state, dict) and isinstance(state.get(STATE_CHANNEL), dict):
            state[STATE_CHANNEL] |= {"run_id": str(new_run_id), "sandbox": True}
        metadata: CheckpointMetadata = {
            "source": "fork",
            "step": source.metadata.get("step", -1),
            "parents": {},
        }
        await saver.aput(
            _config(new_run_id), checkpoint, metadata, dict(checkpoint["channel_versions"])
        )

    async def aclose(self) -> None:
        """Close the pool."""
        await self._pool.close()
        self._saver = None

    async def _tuples(self, run_id: uuid.UUID) -> list[CheckpointTuple]:
        await self.open()
        newest_first = [item async for item in self.saver.alist(_config(run_id))]
        return newest_first[::-1]


def view_of(item: CheckpointTuple, previous_seen: Mapping[str, Any]) -> CheckpointView:
    """Return a checkpoint as the Inspector lists it.

    The step it follows is the node (or nodes, for a fan-out) whose `versions_seen` moved since
    the checkpoint before; the steps that come next are the nodes whose trigger channel holds a
    value they have not seen, and the targets of fan-out tasks still pending.

    Args:
        item: The checkpoint.
        previous_seen: The previous checkpoint's `versions_seen` (empty for the first).
    """
    checkpoint = item.checkpoint
    seen: Mapping[str, Any] = checkpoint["versions_seen"]
    versions: Mapping[str, Any] = checkpoint["channel_versions"]
    # A trigger a node has consumed keeps its version but loses its value.
    waiting: Mapping[str, Any] = checkpoint["channel_values"]
    ran = [node for node, channels in seen.items() if previous_seen.get(node) != channels]
    step = int(item.metadata.get("step", -1))
    if item.metadata.get("source") == FORK_SOURCE:
        ran = [FORK_SOURCE]
    elif step < 0 or START_NODE in ran:
        ran = [INPUT_NODE]
    upcoming = [
        node
        for channel, version in versions.items()
        if channel in waiting
        and (node := _triggered(channel)) is not None
        and seen.get(node, {}).get(channel) != version
    ]
    upcoming += [
        target
        for _task, channel, value, *_ in item.pending_writes or ()
        if channel == TASKS_CHANNEL and (target := getattr(value, "node", None)) is not None
    ]
    at = checkpoint["ts"]
    return CheckpointView(
        id=str(checkpoint["id"]),
        step=step,
        node=",".join(_named(node) for node in sorted(set(ran))) or "start",
        next=[_named(node) for node in dict.fromkeys(upcoming)],
        at=datetime.fromisoformat(at),
    )


async def delete_checkpoints(session: AsyncSession, run_ids: Iterable[uuid.UUID]) -> None:
    """Delete the checkpoints of runs, in the session's transaction.

    Args:
        session: A session whose role may delete from the saver's tables (the app role).
        run_ids: The runs.
    """
    threads = sorted({str(run_id) for run_id in run_ids})
    if not threads:
        return
    for table in SAVER_TABLES:
        await session.execute(
            text(f"DELETE FROM {table} WHERE thread_id = ANY(:threads)"),  # noqa: S608 - fixed names
            {"threads": threads},
        )


def _triggered(channel: str) -> str | None:
    if channel == START_NODE:
        return START_NODE
    if channel.startswith(BRANCH_PREFIX):
        return channel.removeprefix(BRANCH_PREFIX)
    return None


def _named(node: str) -> str:
    return NODE_NAMES.get(node, node)


def _config(run_id: uuid.UUID, checkpoint_id: str | None = None) -> Any:
    configurable: dict[str, str] = {"thread_id": str(run_id), "checkpoint_ns": ""}
    if checkpoint_id is not None:
        configurable["checkpoint_id"] = checkpoint_id
    return {"configurable": configurable}
