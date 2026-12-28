"""`Idempotency-Key` for endpoints that create things, so a retried request never creates twice.

A client that may retry a create (after a timeout, say) sends a key of its choosing. The first
request with that key claims it, inside the same transaction as the create, and stores the
response when it succeeds. A later request with the same key and the same body gets the stored
response again, marked `Idempotent-Replayed: true`. The same key with a different body is a
mistake: 422 `idempotency-key-reuse`.

If the create fails, its transaction rolls back and takes the claim with it, so the client may
retry with the same key. Keys are per user and expire after 24 hours; expired keys of the same
user are deleted when that user sends a new one.

The stored request hash is keyed (HMAC-SHA256). A body can hold what is stored elsewhere only
masked, such as a bank account number, and a plain hash of a body whose other parts are known
could be reversed by trying every value; without the app's secret it can't.
"""

import hashlib
import hmac
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Annotated, Any, Final

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.db import session_clock
from verve.core.errors import Conflict, DomainError
from verve.core.jsontext import compact
from verve.core.models import Base
from verve.core.rls import session_context

IDEMPOTENCY_HEADER: Final = "Idempotency-Key"
REPLAYED_HEADER: Final = "Idempotent-Replayed"
IDEMPOTENCY_TTL: Final = timedelta(hours=24)
MAX_KEY_LENGTH: Final = 255
# The JWT secret also signs tokens, so the hash key is derived from it through a label of its own.
HASH_KEY_LABEL: Final = b"verve idempotency request hash"


class IdempotencyRecord(Base):
    """A claimed idempotency key and, once the request succeeded, its response.

    Attributes:
        user_id: The user who sent the key; keys are per user.
        key: The client's key.
        method: The HTTP method of the request.
        path: The path of the request.
        request_hash: HMAC-SHA256 of the method, path and canonical JSON body (`request_hash`).
        response_status: The status of the stored response.
        response_body: The stored response body.
        created_at: When the key was claimed.
    """

    __tablename__ = "idempotency_keys"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    method: Mapped[str]
    path: Mapped[str]
    request_hash: Mapped[bytes]
    response_status: Mapped[int | None]
    response_body: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime]


class IdempotencyKeyReuse(DomainError):
    """The idempotency key was already used for a different request (422)."""

    status = HTTPStatus.UNPROCESSABLE_CONTENT
    slug = "idempotency-key-reuse"
    title = "Idempotency key reuse"


@dataclass(frozen=True, slots=True)
class IdempotencyKey:
    """The idempotency key of one create request, if the client sent one.

    Attributes:
        key: The client's key, or `None`.
        method: The request's HTTP method.
        path: The request's path.
        hash_key: The key the request hash is made with (`hash_key_for`).
    """

    key: str | None
    method: str
    path: str
    hash_key: bytes = field(repr=False)

    async def replay(self, session: AsyncSession, payload: BaseModel) -> JSONResponse | None:
        """Claim the key, or return the stored response of the earlier identical request.

        Call it before creating anything, in the transaction that creates.

        Args:
            session: The request's session, acting for the signed-in user.
            payload: The parsed request body.

        Returns:
            `None` when the request should go ahead (no key, or the key is new), else the stored
            response to send again.

        Raises:
            IdempotencyKeyReuse: If the key was used with another method, path or body.
            Conflict: If the earlier request with this key has not finished.
        """
        user_id = _user_id(session)
        if self.key is None or user_id is None:
            return None
        hashed = request_hash(self.hash_key, self.method, self.path, payload)
        now = session_clock(session).now()
        await session.execute(
            delete(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_id,
                IdempotencyRecord.created_at < now - IDEMPOTENCY_TTL,
            )
        )
        # A concurrent request with the same key waits here until the first one commits.
        claimed = await session.scalar(
            pg_insert(IdempotencyRecord)
            .values(
                user_id=user_id,
                key=self.key,
                method=self.method,
                path=self.path,
                request_hash=hashed,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "key"])
            .returning(IdempotencyRecord.key)
        )
        if claimed is not None:
            return None
        stored = await session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == user_id, IdempotencyRecord.key == self.key
            )
        )
        if stored is None or not hmac.compare_digest(stored.request_hash, hashed):
            raise IdempotencyKeyReuse(
                "This Idempotency-Key was used for a different request. Use a new key."
            )
        if stored.response_status is None:
            raise Conflict("The first request with this Idempotency-Key has not finished.")
        return JSONResponse(
            stored.response_body,
            status_code=stored.response_status,
            headers={REPLAYED_HEADER: "true"},
        )

    async def save(self, session: AsyncSession, status: int, body: BaseModel) -> None:
        """Store the response of a request that claimed the key, in the same transaction.

        Args:
            session: The request's session.
            status: The response status.
            body: The response body.
        """
        user_id = _user_id(session)
        if self.key is None or user_id is None:
            return
        await session.execute(
            update(IdempotencyRecord)
            .where(IdempotencyRecord.user_id == user_id, IdempotencyRecord.key == self.key)
            .values(response_status=status, response_body=body.model_dump(mode="json"))
        )


async def get_idempotency_key(
    request: Request,
    key: Annotated[
        str | None,
        Header(
            alias=IDEMPOTENCY_HEADER,
            min_length=1,
            max_length=MAX_KEY_LENGTH,
            description="A key of your choosing (1-255 characters); a retry with the same key "
            "and body returns the first response instead of creating again.",
        ),
    ] = None,
) -> IdempotencyKey:
    """FastAPI dependency: the request's idempotency key, if any."""
    secret: SecretStr = request.app.state.jwt_secret
    return IdempotencyKey(
        key=key, method=request.method, path=request.url.path, hash_key=hash_key_for(secret)
    )


IdempotencyDep = Annotated[IdempotencyKey, Depends(get_idempotency_key)]


def _user_id(session: AsyncSession) -> uuid.UUID | None:
    context = session_context(session)
    return None if context is None else context.user_id


def hash_key_for(secret: SecretStr) -> bytes:
    """Derive the key that request hashes are made with from the app's JWT secret."""
    return hmac.new(secret.get_secret_value().encode(), HASH_KEY_LABEL, hashlib.sha256).digest()


def request_hash(hash_key: bytes, method: str, path: str, payload: BaseModel) -> bytes:
    """Return the keyed hash of a request: equal for a retry, irreversible without the key."""
    body = compact(payload.model_dump(mode="json"), sort_keys=True).encode()
    return hmac.new(hash_key, f"{method}\n{path}\n".encode() + body, hashlib.sha256).digest()
