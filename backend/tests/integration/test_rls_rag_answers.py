"""Row-level security, privileges and constraints of the stored answers, by raw SQL.

The seeded company is copied once for this module, with an answer of Priya's, one of Arjun's and
one of Meera's added. Every statement runs in a transaction that is rolled back, and every context
takes turns on one pooled connection, so no context may leak into the next.
"""

import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text

from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import (
    CHANGED,
    REFUSED,
    UNCHANGED,
    attempt,
    persona_principals,
    user_context,
    visible_rows,
)
from testkit.talent import one_connection
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.rls import CONTEXT_KEY
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, reports to Arjun
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
}
ADDED: Final = {name: uuid.uuid4() for name in ("priya_answer", "arjun_answer", "meera_answer")}

# The columns every answer needs, with an abstention's values.
COLUMNS: Final = (
    "created_at, user_id, question, retrieval_mode, retrieved, sources, answer, citations, "
    "grounding, abstained, abstain_reason, latency_ms"
)
ABSTENTION: Final = (
    "now(), %(user)s, 'Can I carry forward unused sick leave?', 'none', '[]', '[]', '', '[]', "
    "'[]', true, 'no_results', 12"
)
ROWS: Final = tuple(
    f"INSERT INTO ai.rag_answers (id, {COLUMNS}) VALUES (%({who}_answer)s, "  # noqa: S608
    + ABSTENTION.replace("%(user)s", f"%({who}_user)s")
    + ")"
    for who in ("priya", "arjun", "meera")
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it.
WRITES: Final = {
    # The asker stores their own answer, and the system may store anyone's.
    "store an answer of Priya's": (
        f"INSERT INTO ai.rag_answers ({COLUMNS}) VALUES ("  # noqa: S608
        + ABSTENTION.replace("%(user)s", ":priya_user")
        + ")",
        "DRDDDR",
    ),
    # Only the asker gives feedback; HR, admins and the system never change an answer.
    "give feedback on Priya's answer": (
        "UPDATE ai.rag_answers SET feedback_helpful = false, feedback_reason = 'wrong', "
        "feedback_note = 'It names the wrong number of days.', feedback_at = now() "
        "WHERE id = :priya_answer",
        "NRNNNN",
    ),
    "give feedback on Arjun's answer": (
        "UPDATE ai.rag_answers SET feedback_helpful = true, feedback_at = now() "
        "WHERE id = :arjun_answer",
        "NNRNNN",
    ),
    # Every other column is fixed once stored, for the asker too.
    "change the question of Priya's answer": (
        "UPDATE ai.rag_answers SET question = 'Can I carry forward casual leave?' "
        "WHERE id = :priya_answer",
        "DDDDDD",
    ),
    "change the answer of Priya's answer": (
        "UPDATE ai.rag_answers SET answer = 'Yes.' WHERE id = :priya_answer",
        "DDDDDD",
    ),
    "delete Priya's answer": (
        "DELETE FROM ai.rag_answers WHERE id = :priya_answer",
        "DDDDDD",
    ),
}

VALID: Final = {
    "rewritten_question": "NULL",
    "history_used": "false",
    "retrieval_mode": "'none'",
    "sources": "'[]'",
    "answer": "''",
    "withheld": "0",
    "abstained": "true",
    "abstain_reason": "'no_results'",
    "threshold": "NULL",
    "threshold_source": "NULL",
    "degraded": "'{}'",
    "model": "NULL",
    "prompt_id": "NULL",
    "prompt_version": "NULL",
    "prompt_sha256": "NULL",
    "feedback_helpful": "NULL",
    "feedback_reason": "NULL",
    "feedback_note": "NULL",
    "feedback_at": "NULL",
}
SHA256: Final = "'" + "a" * 64 + "'"
# (the values that differ from VALID, the constraint that refuses them), stored as the owner.
REFUSALS: Final = {
    "a rewritten question without a conversation": (
        {"rewritten_question": "'Can I carry forward sick leave?'"},
        "ck_rag_answers_rewritten_from_history",
    ),
    "an unknown retrieval mode": (
        {"retrieval_mode": "'semantic'"},
        "ck_rag_answers_retrieval_mode",
    ),
    "more than five sources": (
        {"sources": "'[{}, {}, {}, {}, {}, {}]'"},
        "ck_rag_answers_sources",
    ),
    "sources that are not a list": ({"sources": "'{}'"}, "ck_rag_answers_sources"),
    "an answer of more than 4,000 characters": (
        {"answer": "repeat('a', 4001)"},
        "ck_rag_answers_answer",
    ),
    "a negative count of withheld sentences": ({"withheld": "-1"}, "ck_rag_answers_withheld"),
    "an abstention without its reason": (
        {"abstain_reason": "NULL"},
        "ck_rag_answers_abstained",
    ),
    "a reason without an abstention": ({"abstained": "false"}, "ck_rag_answers_abstained"),
    "an unknown abstention reason": (
        {"abstain_reason": "'unsure'"},
        "ck_rag_answers_abstain_reason",
    ),
    "a threshold without its source": ({"threshold": "0.34"}, "ck_rag_answers_threshold"),
    "an unknown threshold source": (
        {"threshold": "0.34", "threshold_source": "'guessed'"},
        "ck_rag_answers_threshold_source",
    ),
    "an unknown degradation": (
        {"degraded": "'{llm_unavailable,offline}'"},
        "ck_rag_answers_degraded",
    ),
    "a prompt without its digest": (
        {"prompt_id": "'knowledge.answer'", "prompt_version": "1"},
        "ck_rag_answers_prompt",
    ),
    "a digest that is not hexadecimal SHA-256": (
        {
            "prompt_id": "'knowledge.answer'",
            "prompt_version": "1",
            "prompt_sha256": "repeat('Z', 64)",
        },
        "ck_rag_answers_prompt_sha256",
    ),
    "a prompt version 0": (
        {"prompt_id": "'knowledge.answer'", "prompt_version": "0", "prompt_sha256": SHA256},
        "ck_rag_answers_prompt_version",
    ),
    "feedback without its time": ({"feedback_helpful": "true"}, "ck_rag_answers_feedback_at"),
    "a feedback time without feedback": ({"feedback_at": "now()"}, "ck_rag_answers_feedback_at"),
    "a reason on helpful feedback": (
        {"feedback_helpful": "true", "feedback_at": "now()", "feedback_reason": "'wrong'"},
        "ck_rag_answers_feedback_reason",
    ),
    "an unknown feedback reason": (
        {"feedback_helpful": "false", "feedback_at": "now()", "feedback_reason": "'rude'"},
        "ck_rag_answers_feedback_reason_value",
    ),
    "a note without feedback": (
        {"feedback_note": "'Clear.'"},
        "ck_rag_answers_feedback_note_with_feedback",
    ),
    "a note of more than 500 characters": (
        {"feedback_helpful": "true", "feedback_at": "now()", "feedback_note": "repeat('a', 501)"},
        "ck_rag_answers_feedback_note",
    ),
}


@dataclass(frozen=True, slots=True)
class Secured:
    """The module's copy of the seeded company.

    Attributes:
        database: The copy.
        ids: The ids the statements name, by name.
    """

    database: Database
    ids: Mapping[str, Any]


@pytest.fixture(scope="module")
def secured(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Secured]:
    """A copy of the seeded company with the answers of `ROWS` added."""
    copy = copy_database(admin_url, roles, company_template.name)
    people = persona_principals(copy.owner_url)
    ids = ADDED | {f"{who}_user": people[persona].user_id for who, persona in PERSONAS.items()}
    with psycopg.connect(libpq_url(copy.owner_url)) as conn:
        for statement in ROWS:
            conn.execute(statement, ids)
    yield Secured(copy, ids)
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def contexts(secured: Secured) -> dict[str, RequestContext | None]:
    people = persona_principals(secured.database.owner_url)
    personas = {who: user_context(people[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


async def test_each_asker_sees_only_their_own_answers_and_the_system_sees_all(
    secured: Secured, contexts: dict[str, RequestContext | None]
) -> None:
    added = {secured.ids[name]: name for name in ADDED}
    query = text("SELECT id FROM ai.rag_answers WHERE id = ANY(:added)")
    seen: dict[str, set[str]] = {}
    async with one_connection(secured.database.app_url) as sessions:
        for who in WHO:
            async with sessions() as session:
                session.info[CONTEXT_KEY] = contexts[who]
                try:
                    rows = await session.scalars(query, {"added": list(added)})
                    seen[who] = {added[answer_id] for answer_id in rows}
                finally:
                    await session.rollback()
        counted = {
            who: await visible_rows(sessions, contexts[who], "ai.rag_answers") for who in WHO
        }

    # HR and admins included: a question is the asker's own.
    assert seen == {
        "nobody": set(),
        "priya": {"priya_answer"},
        "arjun": {"arjun_answer"},
        "meera": {"meera_answer"},
        "kabir": set(),
        "system": set(ADDED),
    }
    assert counted["nobody"] == 0
    assert counted["system"] >= len(ADDED)


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_answers_its_policy_allows(
    secured: Secured, contexts: dict[str, RequestContext | None], change: str
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.database.app_url) as sessions:
        outcomes = [await attempt(sessions, contexts[who], statement, secured.ids) for who in WHO]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED}


def test_a_complete_answer_with_feedback_is_stored(secured: Secured) -> None:
    values = VALID | {
        "retrieval_mode": "'hybrid_reranked'",
        "sources": "'[{\"n\": 1}]'",
        "answer": "'You can carry forward up to 10 days [1].'",
        "abstained": "false",
        "abstain_reason": "NULL",
        "threshold": "0.34",
        "threshold_source": "'fake'",
        "degraded": "'{grounding_lexical}'",
        "model": "'fake/chat-v1'",
        "prompt_id": "'knowledge.answer'",
        "prompt_version": "1",
        "prompt_sha256": SHA256,
        "feedback_helpful": "false",
        "feedback_reason": "'incomplete'",
        "feedback_note": "'It leaves out the cap.'",
        "feedback_at": "now()",
    }

    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        conn.execute(insert(values), secured.ids)
        conn.rollback()


@pytest.mark.parametrize("case", list(REFUSALS))
def test_the_constraints_refuse_an_inconsistent_answer(secured: Secured, case: str) -> None:
    changed, constraint = REFUSALS[case]

    with psycopg.connect(libpq_url(secured.database.owner_url)) as conn:
        with pytest.raises(psycopg.errors.CheckViolation) as refused:
            conn.execute(insert(VALID | changed), secured.ids)
        conn.rollback()

    assert refused.value.diag.constraint_name == constraint


def insert(values: Mapping[str, str]) -> str:
    """Return an INSERT of an answer of Priya's with the given SQL values."""
    names = ", ".join(values)
    sql_values = ", ".join(values.values())
    return (
        f"INSERT INTO ai.rag_answers (created_at, user_id, question, retrieved, citations, "  # noqa: S608
        f"grounding, latency_ms, {names}) VALUES (now(), %(priya_user)s, "
        f"'Can I carry forward unused sick leave?', '[]', '[]', '[]', 12, {sql_values})"
    )
