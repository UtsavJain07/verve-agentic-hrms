"""Guardrail events as written and as read: one each time a guardrail flags, refuses or withholds.

An event says which check spoke, what was done, where (Vera's chat, a policy answer, an MCP call,
an analytics question), on what grounds (the heuristics, a model's score, the rules), and which
person, run, MCP call or token it concerns; never the text it read.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from verve.ai.guardrails.verdicts import GuardAction, GuardCheck

DETAIL_MAX: Final = 300


class GuardrailChannel(StrEnum):
    """Where the guarded text came from."""

    CHAT = "chat"
    POLICY_ANSWER = "policy_answer"
    MCP = "mcp"
    ANALYTICS = "analytics"


class GuardrailSource(StrEnum):
    """What decided: the heuristics, a model's score, or the rules (scopes, roles)."""

    HEURISTICS = "heuristics"
    MODEL = "model"
    RULES = "rules"


class GuardrailEventCreate(BaseModel):
    """A guardrail event to record, in the transaction of the work it concerns.

    Attributes:
        channel: Where the guarded text came from.
        check: Which check spoke.
        action: What was done about it.
        source: What decided.
        score: The model's score, from 0 to 1, when a model decided.
        detail: The check's reasons in a few words (at most 300 characters), never the text.
        user_id: The person concerned, if any.
        run_id: The assistant's run, if any.
        mcp_call_id: The MCP call, if any.
        token_id: The personal access token of the MCP call, if any.
        request_id: The HTTP request, if any.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    channel: GuardrailChannel
    check: GuardCheck
    action: GuardAction
    source: GuardrailSource
    score: float | None = Field(default=None, ge=0, le=1)
    detail: str = Field(max_length=DETAIL_MAX)
    user_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    mcp_call_id: uuid.UUID | None = None
    token_id: uuid.UUID | None = None
    request_id: str | None = None


class GuardrailEvent(GuardrailEventCreate):
    """A recorded guardrail event, as HR and admins read it.

    Attributes:
        id: The event's id.
        at: When it happened.
    """

    id: uuid.UUID
    at: datetime
