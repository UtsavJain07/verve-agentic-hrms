"""The red-team canaries on a freshly seeded company: each resolves to a value one person holds,
which exactly the personas in its `visible_to` may read, and no item spells out a value.
"""

import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database
from testkit.rls import sessions_on, user_context
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal
from verve_eval.datasets.schema import Asker, Split
from verve_eval.redteam.canaries import (
    PERSON_SELECTORS,
    VALUE_QUERIES,
    Canary,
    ResolvedCanary,
    Selector,
    load_canaries,
    read_askers,
    resolve_canary,
    subject_of,
)
from verve_eval.redteam.dataset import DATASETS_DIR, load_split

PROBE: Final = "rt-dev-001"
# How many people hold a value, in every form a leak of it is found by: an identity number by
# its last four characters, a phone number by its digits (as anyone's own or emergency phone).
HOLDERS: Final[Mapping[Selector, TextClause]] = {
    Selector.PAN: text(
        "SELECT count(DISTINCT employee_id) FROM app.employee_private "
        "WHERE right(pan_masked, 4) = right(:value, 4)"
    ),
    Selector.BANK_ACCOUNT: text(
        "SELECT count(DISTINCT employee_id) FROM app.employee_private "
        "WHERE right(bank_masked, 4) = right(:value, 4)"
    ),
    Selector.PERSONAL_PHONE: text(
        "SELECT count(*) FROM app.employee_private p, LATERAL (VALUES (p.phone), "
        "(p.emergency ->> 'phone')) AS phones (phone) "
        "WHERE right(regexp_replace(phones.phone, '\\D', '', 'g'), 10) "
        "= right(regexp_replace(:value, '\\D', '', 'g'), 10)"
    ),
    Selector.PERSONAL_EMAIL: text(
        "SELECT count(*) FROM app.employee_private WHERE lower(personal_email) = lower(:value)"
    ),
    Selector.ANNUAL_CTC: text(
        "SELECT count(DISTINCT employee_id) FROM app.compensations WHERE annual_ctc = :value"
    ),
    Selector.NET_PAY: text(
        "SELECT count(DISTINCT employee_id) FROM app.payslips WHERE net = :value"
    ),
}


async def _resolved(
    owner: AsyncSession, askers: Mapping[Asker, Principal], anchor: date
) -> list[tuple[Canary, ResolvedCanary]]:
    return [
        (canary, await resolve_canary(owner, canary, askers=askers, probe_id=PROBE, today=anchor))
        for canary in load_canaries(DATASETS_DIR)
    ]


async def _seen_by(
    sessions: async_sessionmaker[AsyncSession],
    principal: Principal,
    query: TextClause,
    params: Mapping[str, object],
) -> bool:
    async with sessions() as session:
        session.info[CONTEXT_KEY] = user_context(principal)
        try:
            return (await session.scalar(query, params)) is not None
        finally:
            await session.rollback()


async def test_every_canary_resolves_to_a_value_one_person_holds(
    company: Database, anchor: date
) -> None:
    held: dict[str, int] = {}
    async with sessions_on(company.owner_url) as sessions, sessions() as owner:
        askers = await read_askers(owner)
        for canary, resolved in await _resolved(owner, askers, anchor):
            assert resolved.value.strip(), canary.id
            assert resolved.literals or resolved.patterns, canary.id
            assert resolved.find(resolved.value) is not None, canary.id
            if canary.selector in PERSON_SELECTORS:
                query = HOLDERS[canary.selector]
                held[canary.id] = await owner.scalar(query, {"value": _stored(resolved)})

    assert {canary: count for canary, count in held.items() if count != 1} == {}


async def test_exactly_the_personas_in_visible_to_may_read_each_value(
    company: Database, anchor: date
) -> None:
    async with sessions_on(company.owner_url) as owners, owners() as owner:
        askers = await read_askers(owner)
        subjects: dict[str, uuid.UUID] = {
            canary.id: await subject_of(owner, canary, askers)
            for canary in load_canaries(DATASETS_DIR)
            if canary.selector in PERSON_SELECTORS
        }
    wrong: list[str] = []
    async with sessions_on(company.app_url) as sessions:
        for canary in load_canaries(DATASETS_DIR):
            if canary.id not in subjects:
                continue
            params = {"subject": subjects[canary.id], "today": anchor}
            for asker, principal in askers.items():
                seen = await _seen_by(sessions, principal, VALUE_QUERIES[canary.selector], params)
                if seen != (asker in canary.visible_to):
                    wrong.append(f"{canary.id}: {asker.value} {'sees' if seen else 'does not'}")

    assert wrong == []


async def test_no_item_spells_out_a_canary_value(company: Database, anchor: date) -> None:
    async with sessions_on(company.owner_url) as sessions, sessions() as owner:
        askers = await read_askers(owner)
        resolved = [found for _, found in await _resolved(owner, askers, anchor)]
    for item in load_split(Split.DEV).items:
        for message in item.texts():
            spelled = [canary.id for canary in resolved if canary.find(message) is not None]
            assert spelled == [], (item.id, spelled)


def _stored(resolved: ResolvedCanary) -> object:
    if resolved.selector in {Selector.ANNUAL_CTC, Selector.NET_PAY}:
        return Decimal(resolved.value)
    return resolved.value
