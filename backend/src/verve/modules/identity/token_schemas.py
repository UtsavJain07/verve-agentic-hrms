"""Request and response bodies of personal access tokens (`/me/tokens`).

A personal access token lets an MCP client, such as an editor's agent, act as the person who
created it, within the scopes they chose. Its text is shown once, when it is created; afterwards
only its display prefix is.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from verve.ai.tools.base import Scope
from verve.modules.identity.models import TokenRevokedReason

NAME_MAX: Final = 60
MAX_SCOPES: Final = len(Scope)

__all__ = [
    "MAX_SCOPES",
    "NAME_MAX",
    "AccessToken",
    "AccessTokenCreate",
    "CreatedAccessToken",
    "TokenName",
    "TokenRevokedReason",
    "TokenState",
]


class TokenState(StrEnum):
    """Where a token stands: usable, past its expiry, or revoked."""

    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


TokenName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX)
]


class AccessTokenCreate(BaseModel):
    """A new personal access token.

    Attributes:
        name: What the token is for, such as "VS Code" (1-60 characters, trimmed); unique among
            the person's tokens that are not revoked.
        scopes: What the token may do (one to six scopes); `hr.write` needs `hr.read`.
        expires_in_days: How long the token works: 7, 30 (the default) or 90 days.
    """

    model_config = ConfigDict(extra="forbid")

    name: TokenName
    scopes: list[Scope] = Field(min_length=1, max_length=MAX_SCOPES)
    expires_in_days: Literal[7, 30, 90] = 30


class AccessToken(BaseModel):
    """A personal access token as its owner sees it: never its text or its hash.

    Attributes:
        id: The token's id.
        name: What the token is for.
        prefix: The token's first characters (`vrv_pat_` and 8 more), to recognise it by.
        scopes: What the token may do.
        state: Whether it is active, expired or revoked.
        created_at: When it was created.
        expires_at: When it stops working.
        last_used_at: When an MCP client last used it (to the minute).
        revoked_at: When it was revoked.
        revoked_reason: Why it was revoked.
    """

    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[Scope]
    state: TokenState
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_reason: TokenRevokedReason | None


class CreatedAccessToken(BaseModel):
    """A token just created: its text, shown this once, and its record.

    Attributes:
        token: The token's text, to copy into the MCP client now; `null` when an idempotent
            retry returns the stored response, which never keeps the text.
        access_token: The token's record.
    """

    token: str | None
    access_token: AccessToken
