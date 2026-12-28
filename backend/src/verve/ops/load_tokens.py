"""Tokens for load tests: short-lived sign-in tokens and `load-<n>` personal access tokens.

A load test signs in 150 people within a minute, which the sign-in limits would throttle, so the
command line mints the tokens the identity service would issue instead (dev and test only; the
command refuses other profiles). Sign-in tokens are ordinary 15-minute access tokens; the
personal access tokens are created, audited and revoked through the identity service, each in its
holder's own transaction, as if the holder had made it on the Access tokens page.
"""

import math
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from verve.ai.tools.base import Scope
from verve.core.clock import Clock
from verve.core.context import Channel, RequestContext, system_context
from verve.core.db import transaction
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role, encode_access_token
from verve.modules.identity.access_tokens import available_scopes, create_token, revoke_token
from verve.modules.identity.models import PersonalAccessToken, User
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.identity.token_schemas import AccessTokenCreate
from verve.modules.org.cards import employed_on
from verve.modules.org.models import Employee

FORMAT_VERSION: Final = 1
NAME_PREFIX: Final = "load-"
# Only names this command gives are revoked, so a person's own "load-balancer" token stays.
NAME_PATTERN: Final = "^load-[0-9]+$"
# The k6 `mcp` scenario's spread: each person's MCP calls share one per-person limit.
MIN_HOLDERS: Final = 5
MAX_PER_HOLDER: Final = 2
# Managers, HR and admins can approve leave, which `team_calendar` needs; in this order.
HOLDER_ROLES: Final = (Role.MANAGER, Role.HR, Role.ADMIN)
TOKEN_SCOPES: Final = (Scope.HR_READ,)
# The shortest lifetime a personal access token can have; the run revokes it within minutes.
TOKEN_DAYS: Final = 7
REASON: Final = "load_tokens"

Report = aliased(Employee, name="report")


class LoadTokensError(Exception):
    """The database cannot give the tokens asked for: it is not seeded, or too few can hold one."""


@dataclass(frozen=True, slots=True)
class Person:
    """A user who can be given a token, with what a load script needs to know of them.

    Attributes:
        user_id: The user.
        email: Their sign-in email.
        role: Their role.
        employee_id: Their employee record, if any.
        code: Their employee code, if any.
        manager_id: Their manager's employee record, if any.
        is_manager: Whether someone who counts in today's headcount reports to them.
    """

    user_id: uuid.UUID
    email: str
    role: Role
    employee_id: uuid.UUID | None
    code: str | None
    manager_id: uuid.UUID | None
    is_manager: bool

    @property
    def principal(self) -> Principal:
        """The person as a signed-in principal, without a sign-in session."""
        return Principal(user_id=self.user_id, employee_id=self.employee_id, role=self.role)

    def describe(self) -> dict[str, Any]:
        """The person's fields as the tokens file gives them."""
        return {
            "user_id": str(self.user_id),
            "employee_id": None if self.employee_id is None else str(self.employee_id),
            "code": self.code,
            "role": self.role.value,
            "manager_id": None if self.manager_id is None else str(self.manager_id),
            "is_manager": self.is_manager,
        }


@dataclass(frozen=True, slots=True)
class Minted:
    """What `mint_load_tokens` made.

    Attributes:
        document: The tokens file's content.
        employees_found: How many people count in today's headcount and can sign in; fewer
            than asked for means every one of them got a token.
    """

    document: dict[str, Any]
    employees_found: int


def pick_holders(people: Iterable[Person], pats: int) -> list[Person]:
    """Choose who holds each of `pats` tokens: at least 5 people, at most 2 tokens each.

    The holders are managers, HR people and admins whose role can give a token `hr.read`, taken in
    turn from each role (by employee code within it) so the scenario sees every kind of reach.
    The demo personas are left out: their token lists are what visitors see.

    Args:
        people: The people who count in today's headcount and can sign in.
        pats: How many tokens to make.

    Returns:
        One holder for each token, in token order; a holder appears at most twice.

    Raises:
        LoadTokensError: If too few people can hold a token.
    """
    if pats <= 0:
        return []
    wanted = min(pats, max(MIN_HOLDERS, math.ceil(pats / MAX_PER_HOLDER)))
    personas = {email.lower() for email in PERSONA_EMAILS.values()}
    queues = {
        role: sorted(
            (
                person
                for person in people
                if person.role is role
                and person.email.lower() not in personas
                and set(TOKEN_SCOPES) <= available_scopes(role)
            ),
            key=lambda person: person.code or "",
        )
        for role in HOLDER_ROLES
    }
    chosen: list[Person] = []
    while len(chosen) < wanted and any(queues.values()):
        for role in HOLDER_ROLES:
            if queues[role] and len(chosen) < wanted:
                chosen.append(queues[role].pop(0))
    if len(chosen) < wanted:
        raise LoadTokensError(
            f"{pats} personal access tokens need {wanted} managers, HR people or admins "
            f"(at most {MAX_PER_HOLDER} tokens each) besides the personas; "
            f"the database has {len(chosen)}."
        )
    return [chosen[index % wanted] for index in range(pats)]


async def revoke_load_tokens(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Revoke every `load-<n>` token that is not revoked yet, each by its holder.

    Args:
        sessions: A session factory on the app role's database URL.

    Returns:
        How many tokens were revoked.
    """
    async with transaction(sessions, system_context(REASON)) as session:
        rows = (
            await session.execute(
                select(PersonalAccessToken.id, User.id, User.employee_id, User.role)
                .join(User, User.id == PersonalAccessToken.user_id)
                .where(
                    PersonalAccessToken.revoked_at.is_(None),
                    func.lower(PersonalAccessToken.name).regexp_match(NAME_PATTERN),
                )
                .order_by(PersonalAccessToken.user_id, PersonalAccessToken.id)
            )
        ).all()
    for token_id, user_id, employee_id, role in rows:
        principal = Principal(user_id=user_id, employee_id=employee_id, role=role)
        async with transaction(sessions, _as(principal)) as session:
            await revoke_token(session, principal, token_id)
    return len(rows)


async def mint_load_tokens(  # noqa: PLR0913 - keyword-only, one per command-line option or key
    sessions: async_sessionmaker[AsyncSession],
    *,
    clock: Clock,
    ids: IdFactory,
    secret: str,
    ttl: timedelta,
    personas: bool,
    employees: int,
    pats: int,
) -> Minted:
    """Mint sign-in tokens for the personas and employees, and create `load-<n>` tokens.

    Earlier `load-<n>` tokens must be revoked first (`revoke_load_tokens`), or the names clash.
    If creating a personal access token fails, the ones already created are revoked again.

    Args:
        sessions: A session factory on the app role's database URL.
        clock: The API's clock, so the API accepts the tokens' times.
        ids: New ids (token ids and the tokens' `jti`).
        secret: The API's signing key (`JWT_SECRET`).
        ttl: How long a sign-in token is valid.
        personas: Whether to mint a sign-in token for each demo persona.
        employees: How many people, by employee code, get a sign-in token.
        pats: How many personal access tokens to create.

    Returns:
        The tokens file's content, and how many people could have had a sign-in token.

    Raises:
        LoadTokensError: If a persona is missing or too few people can hold a token.
    """
    today = clock.today()
    async with transaction(sessions, system_context(REASON)) as session:
        people = await _people(session, today)
        persona_people = await _personas(session, today) if personas else {}
    holders = pick_holders(people, pats)
    expires_at: datetime | None = None

    def sign_in(person: Person) -> dict[str, Any]:
        nonlocal expires_at
        token, expires_at = encode_access_token(
            person.principal, clock=clock, ids=ids, secret=secret, ttl=ttl
        )
        return {"token": token, **person.describe()}

    document: dict[str, Any] = {
        "version": FORMAT_VERSION,
        "issued_at": clock.now().isoformat(),
        "expires_at": None,
        "personas": {persona.value: sign_in(person) for persona, person in persona_people.items()},
        "employees": [sign_in(person) for person in people[:employees]],
        "pats": [],
    }
    document["expires_at"] = None if expires_at is None else expires_at.isoformat()
    try:
        for number, holder in enumerate(holders, start=1):
            document["pats"].append(await _create(sessions, holder, number, clock=clock, ids=ids))
    except BaseException:
        await revoke_load_tokens(sessions)
        raise
    return Minted(document=document, employees_found=len(people))


async def _create(
    sessions: async_sessionmaker[AsyncSession],
    holder: Person,
    number: int,
    *,
    clock: Clock,
    ids: IdFactory,
) -> dict[str, Any]:
    """Create token `load-<number>` for `holder`, in their own transaction."""
    body = AccessTokenCreate(
        name=f"{NAME_PREFIX}{number}", scopes=list(TOKEN_SCOPES), expires_in_days=TOKEN_DAYS
    )
    async with transaction(sessions, _as(holder.principal)) as session:
        created = await create_token(session, holder.principal, body, clock=clock, ids=ids)
    return {
        "name": body.name,
        "token": created.token,
        "token_id": str(created.access_token.id),
        "scopes": [str(scope) for scope in TOKEN_SCOPES],
        **holder.describe(),
    }


def _as(principal: Principal) -> RequestContext:
    """The person's own context, as the web app's requests have it."""
    return RequestContext(principal=principal, channel=Channel.UI)


def _reports_today(today: date) -> Any:
    """Whether someone who counts in the headcount on `today` reports to the outer employee."""
    return exists().where(
        Report.manager_id == Employee.id,
        Report.join_date <= today,
        or_(Report.exit_date.is_(None), Report.exit_date > today),
    )


async def _people(session: AsyncSession, today: date) -> list[Person]:
    """The people who count in today's headcount and can sign in, by employee code."""
    rows = (
        await session.execute(
            select(
                User.id,
                User.email,
                User.role,
                Employee.id,
                Employee.code,
                Employee.manager_id,
                _reports_today(today),
            )
            .join(Employee, Employee.id == User.employee_id)
            .where(User.is_active, employed_on(today))
            .order_by(Employee.code)
        )
    ).all()
    return [_person(row) for row in rows]


async def _personas(session: AsyncSession, today: date) -> dict[Persona, Person]:
    """The five personas' users, in persona order.

    Raises:
        LoadTokensError: If a persona has no active user (the database is not seeded).
    """
    emails = {email.lower(): persona for persona, email in PERSONA_EMAILS.items()}
    rows = (
        await session.execute(
            select(
                User.id,
                User.email,
                User.role,
                Employee.id,
                Employee.code,
                Employee.manager_id,
                _reports_today(today),
            )
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(User.is_active, func.lower(User.email).in_(sorted(emails)))
        )
    ).all()
    found = {emails[str(row[1]).lower()]: _person(row) for row in rows}
    missing = [PERSONA_EMAILS[persona] for persona in PERSONA_EMAILS if persona not in found]
    if missing:
        raise LoadTokensError(
            f"No active user has these persona emails: {', '.join(missing)}. Seed the database "
            "first (make seed)."
        )
    return {persona: found[persona] for persona in PERSONA_EMAILS}


def _person(row: Sequence[Any]) -> Person:
    """A `Person` from a row of `_people` or `_personas`."""
    user_id, email, role, employee_id, code, manager_id, is_manager = row
    return Person(
        user_id=user_id,
        email=str(email),
        role=Role(role),
        employee_id=employee_id,
        code=code,
        manager_id=manager_id,
        is_manager=bool(is_manager),
    )
