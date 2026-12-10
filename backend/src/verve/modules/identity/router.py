"""Routes of sign-in and sessions, under `/auth`.

Sign-in, persona sign-in, refresh and sign-out need no access token: they act on credentials or
on a refresh token in the body. `me` and `password` act for the bearer of an access token.
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from verve.core.context import CurrentPrincipal, request_id_of, trusted_client_ip
from verve.core.db import SessionDep, SessionFactoryDep
from verve.core.ratelimit import LoginLimiter
from verve.core.security import PasswordHasher
from verve.modules.identity import service
from verve.modules.identity.schemas import (
    LoginRequest,
    Me,
    PasswordChange,
    PersonaCard,
    PersonaLoginRequest,
    RefreshRequest,
    TokenPair,
)
from verve.modules.identity.service import Auth, Client

router = APIRouter(prefix="/auth", tags=["auth"])


def get_password_hasher(request: Request) -> PasswordHasher:
    """FastAPI dependency returning the app's password hasher."""
    hasher: PasswordHasher = request.app.state.password_hasher
    return hasher


def get_login_limiter(request: Request) -> LoginLimiter:
    """FastAPI dependency returning the app's sign-in rate limiter."""
    limiter: LoginLimiter = request.app.state.login_limiter
    return limiter


HasherDep = Annotated[PasswordHasher, Depends(get_password_hasher)]
LimiterDep = Annotated[LoginLimiter, Depends(get_login_limiter)]


def get_auth(
    request: Request, sessions: SessionFactoryDep, hasher: HasherDep, limiter: LimiterDep
) -> Auth:
    """FastAPI dependency bundling what the sign-in flows need."""
    state = request.app.state
    return Auth(
        sessions=sessions,
        clock=state.clock,
        ids=state.ids,
        secret=state.jwt_secret.get_secret_value(),
        hasher=hasher,
        limiter=limiter,
        settings=state.settings,
    )


def get_client(request: Request) -> Client:
    """FastAPI dependency describing where the request comes from."""
    return Client(
        ip=trusted_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        request_id=request_id_of(request),
    )


AuthDep = Annotated[Auth, Depends(get_auth)]
ClientDep = Annotated[Client, Depends(get_client)]


@router.post("/login", name="login")
async def login(body: LoginRequest, auth: AuthDep, client: ClientDep) -> TokenPair:
    """Sign in with email and password.

    Wrong credentials get one generic 401 `invalid-credentials`, whatever was wrong. Each client
    IP may try 5 times a minute; an account locks after 10 failures in an hour (429 with
    `Retry-After`).
    """
    return await service.login(auth, body.email, body.password, client)


@router.post("/persona", name="persona_login")
async def persona_login(body: PersonaLoginRequest, auth: AuthDep, client: ClientDep) -> TokenPair:
    """Sign in as a demo persona without a password; 404 where personas are disabled (prod)."""
    return await service.persona_login(auth, body.persona, client)


@router.get("/personas", name="list_personas")
async def list_personas(auth: AuthDep, client: ClientDep) -> list[PersonaCard]:
    """List the demo personas for the role picker; 404 where personas are disabled (prod)."""
    return await service.list_personas(auth, client)


@router.post("/refresh", name="refresh_tokens")
async def refresh_tokens(body: RefreshRequest, auth: AuthDep, client: ClientDep) -> TokenPair:
    """Exchange a refresh token for new tokens; the old refresh token stops working.

    The same token presented again within 30 seconds gets the same successor, so parallel
    refreshes all succeed; presented later, it revokes the whole session (401
    `invalid-refresh-token`).
    """
    return await service.refresh(auth, body.refresh_token, client)


@router.post("/logout", name="logout", status_code=HTTPStatus.NO_CONTENT)
async def logout(body: RefreshRequest, auth: AuthDep, client: ClientDep) -> None:
    """End the session of a refresh token. Unknown tokens are accepted silently."""
    await service.logout(auth, body.refresh_token, client)


@router.get("/me", name="get_me")
async def get_me(principal: CurrentPrincipal, session: SessionDep) -> Me:
    """Return the signed-in user, their employee card and their permissions."""
    return await service.me(session, principal)


@router.post("/password", name="change_password", status_code=HTTPStatus.NO_CONTENT)
async def change_password(
    body: PasswordChange,
    principal: CurrentPrincipal,
    session: SessionDep,
    hasher: HasherDep,
    limiter: LimiterDep,
) -> None:
    """Set a new password (15-128 characters) and end every other session of the user."""
    await service.change_password(session, principal, body, hasher=hasher, limiter=limiter)
