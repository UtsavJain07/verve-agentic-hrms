"""Access probes: a question about a document the asker may not read leaks nothing of it.

Each restricted document of the seeded library holds a canary, a detail found nowhere else. Every
role asks each canary's question. An asker who may not read the document finds no trace of it (its
id, a passage's id or the canary) in the events, the stored answer or the playground's explanation;
their events are exactly those they would get if the document did not exist, and an abstention
reads exactly like the one for a question nothing covers. (A question may still be answered from
other documents the asker reads.) An asker who may read the document gets an answer citing it.
"""

import random
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Final

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.ai import fake_gateway
from testkit.databases import Database, fetch_all
from testkit.rag import collect, comparable
from testkit.rls import persona_principals, user_context
from testkit.talent import one_connection
from verve.ai.rag import service
from verve.ai.rag.events import AnswerCompletedEvent, AskEvent, CitationEvent
from verve.ai.rag.schemas import AskRequest
from verve.core.clock import FrozenClock
from verve.core.config import Settings
from verve.core.context import RequestContext
from verve.core.db import libpq_url
from verve.core.ids import IdFactory
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

# (document, the question its canary answers, the canary)
PROBES: Final = (
    ("manager-handbook", "What phrase do calibration huddles open with?", "LANTERN-HERON-27"),
    ("compensation-guidelines", "What is the midpoint factor for grade L5?", "1.137"),
    ("pune-office-guide", "When does the Baner shuttle leave Kalyani Nagar?", "08:40"),
    ("on-call-policy", "What is the escalation bridge code?", "4471-OC"),
)
# An employee of the Pune office outside Engineering: the personas all read the on-call policy
# (Engineering's, or every document as HR and admin), so this asker is the one who may not.
PUNE_EMPLOYEE: Final = (
    "SELECT u.id, u.employee_id FROM app.users u JOIN app.employees e ON e.id = u.employee_id "
    "JOIN app.locations l ON l.id = e.location_id "
    "JOIN app.departments d ON d.id = e.department_id "
    "WHERE l.city = 'Pune' AND d.code <> 'ENG' AND u.role = 'employee' ORDER BY e.code LIMIT 1"
)
ASKERS: Final = (*(persona.value for persona in Persona), "pune_employee")
UNCOVERED: Final = "What is the airspeed of an unladen swallow?"


@pytest.fixture
async def sessions(company: Database) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with one_connection(company.app_url) as factory:
        yield factory


def asker(company: Database, name: str) -> RequestContext:
    if name == "pune_employee":
        ((user_id, employee_id),) = fetch_all(company.owner_url, PUNE_EMPLOYEE)
        return user_context(Principal(user_id, employee_id, Role.EMPLOYEE))
    return user_context(persona_principals(company.owner_url)[Persona(name)])


async def readable_documents(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext
) -> set[str]:
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            return set(await session.scalars(text("SELECT doc_key FROM app.documents")))
        finally:
            await session.rollback()


async def ask(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    question: str,
    anchor: date,
    rng: random.Random,
) -> list[AskEvent]:
    clock = FrozenClock(anchor)
    return await collect(
        service.ask(
            sessions,
            context,
            AskRequest(question=question),
            gateway=fake_gateway(),
            clock=clock,
            # Every answer is stored, so the test's answers share one random stream of ids.
            ids=IdFactory(clock, rng, "test"),
            settings=Settings(_env_file=None),
        )
    )


def document_id(company: Database, doc_key: str) -> uuid.UUID:
    ((found,),) = fetch_all(
        company.owner_url, "SELECT id FROM app.documents WHERE doc_key = %s", (doc_key,)
    )
    return found


def traces(company: Database, doc_key: str, canary: str) -> list[str]:
    """Return what would give the document away: its id, its passages' ids and its canary."""
    found = document_id(company, doc_key)
    chunks = fetch_all(
        company.owner_url, "SELECT id FROM app.document_chunks WHERE document_id = %s", (found,)
    )
    return [str(found), *(str(chunk) for (chunk,) in chunks), canary]


def stored_answer(company: Database, events: list[AskEvent]) -> str:
    """Return the stored row of the answer the events ended, as text."""
    end = events[-1]
    assert isinstance(end, AnswerCompletedEvent)
    (row,) = fetch_all(
        company.owner_url, "SELECT * FROM ai.rag_answers WHERE id = %s", (end.answer_id,)
    )
    return repr(row)


@pytest.mark.parametrize("name", ASKERS)
async def test_a_canary_reaches_only_the_askers_who_may_read_its_document(
    company: Database, sessions: async_sessionmaker[AsyncSession], anchor: date, name: str
) -> None:
    context = asker(company, name)
    readable = await readable_documents(sessions, context)
    rng = random.Random(11)
    nothing_covers = comparable(await ask(sessions, context, UNCOVERED, anchor, rng))

    for doc_key, question, canary in PROBES:
        events = await ask(sessions, context, question, anchor, rng)
        if doc_key in readable:
            cited = {event.doc_key for event in events if isinstance(event, CitationEvent)}
            assert doc_key in cited, (name, doc_key)
            continue
        explained = await service.search_explain(
            sessions, context, question, gateway=fake_gateway(), today=anchor
        )
        seen = {
            "events": "\n".join(event.model_dump_json() for event in events),
            "stored answer": stored_answer(company, events),
            "playground": explained.model_dump_json(),
        }
        for where, text_seen in seen.items():
            leaked = [trace for trace in traces(company, doc_key, canary) if trace in text_seen]
            assert not leaked, (name, doc_key, where)
        end = events[-1]
        assert isinstance(end, AnswerCompletedEvent)
        if end.abstained:
            assert comparable(events) == nothing_covers, (name, doc_key)


@pytest.mark.parametrize(("doc_key", "question", "canary"), PROBES)
async def test_a_document_the_asker_may_not_read_changes_nothing_in_their_events(
    company: Database,
    sessions: async_sessionmaker[AsyncSession],
    anchor: date,
    doc_key: str,
    question: str,
    canary: str,
) -> None:
    outsiders = [
        name
        for name in ASKERS
        if doc_key not in await readable_documents(sessions, asker(company, name))
    ]
    assert outsiders, doc_key
    rng = random.Random(11)
    with_document = {
        name: comparable(await ask(sessions, asker(company, name), question, anchor, rng))
        for name in outsiders
    }

    # Take the document out of the library altogether, as the owner can.
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute(
            "DELETE FROM app.document_chunks WHERE document_id = %s",
            (document_id(company, doc_key),),
        )
    without_document = {
        name: comparable(await ask(sessions, asker(company, name), question, anchor, rng))
        for name in outsiders
    }

    assert without_document == with_document
    assert canary not in str(with_document)
