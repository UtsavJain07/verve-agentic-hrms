"""Response bodies of the admin views of the mock email outbox and the background jobs."""

import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from verve.core.schemas import Instant
from verve.modules.events.models import Topic


class Email(BaseModel):
    """A (mock) email: stored for admins to read; nothing is ever sent.

    Attributes:
        id: Its id.
        to_address: The recipient.
        subject: The subject line.
        body_text: The plain-text body.
        kind: The event topic it came from.
        event_id: The event it came from.
        created_at: When it was "sent".
    """

    id: uuid.UUID
    to_address: str
    subject: str
    body_text: str
    kind: Topic
    event_id: uuid.UUID | None
    created_at: Instant


class JobStatus(StrEnum):
    """Where a background job stands."""

    TODO = "todo"
    DOING = "doing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ABORTING = "aborting"
    ABORTED = "aborted"


class Job(BaseModel):
    """A background job.

    Attributes:
        id: Its id.
        queue: The queue it runs on.
        task: The task it runs.
        status: Where it stands; `failed` jobs are the dead letters an admin may retry.
        args: Its arguments.
        attempts: How many times it was retried.
        scheduled_at: When it may run, if it waits for a time.
        last_event_at: When it last changed state.
    """

    id: int
    queue: str
    task: str
    status: JobStatus
    args: dict[str, Any]
    attempts: int
    scheduled_at: Instant | None
    last_event_at: Instant | None
