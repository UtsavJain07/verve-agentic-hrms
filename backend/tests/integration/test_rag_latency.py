"""Retrieval without the chat model stays under 250 ms at the 95th percentile.

The questions are the RAG dev split's 50 answerable and unanswerable ones when it is present,
each asked by its own asker, and otherwise 25 questions of this module asked by an employee and a
manager. Retrieval runs whether or not the answer then abstains, so both kinds count; the access
probes are left out. The fake provider embeds and reranks in process, so the time measured is the
database's and the code's.
"""

import json
import statistics
import time
from datetime import date
from pathlib import Path
from typing import Final

from testkit.ai import fake_gateway
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals, sessions_on, user_context
from testkit.timing import budget
from verve.ai.llm import BudgetClass, CallContext, Purpose
from verve.ai.rag.retrieval import retrieve
from verve.core.context import RequestContext
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

P95_SECONDS: Final = 0.25
# The dev split's questions that are timed: its access probes are left out.
TIMED_KINDS: Final = frozenset({"answerable", "unanswerable"})
DEV_QUESTIONS: Final = 50
DEV_SPLIT: Final = Path(__file__).resolve().parents[3] / "evals" / "datasets" / "rag" / "dev.jsonl"
CALL: Final = CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.EVAL)
QUESTIONS: Final = (
    "How many days of earned leave can I carry forward?",
    "Can unused sick leave be carried forward to next year?",
    "What are the core working hours?",
    "How do I regularise a missed punch?",
    "How many days a week can I work from home?",
    "What is the daily allowance for travel to a metro city?",
    "Which expenses need a receipt?",
    "How do I report harassment at work?",
    "What gifts may I accept from a vendor?",
    "What health insurance cover does the company give?",
    "When is the salary credited each month?",
    "How is professional tax deducted?",
    "How often must I change my password?",
    "What should I do if I lose my laptop?",
    "Which holidays does the Bengaluru office observe?",
    "What do I need to bring on my first day?",
    "Who approves my leave when my manager is away?",
    "Is maternity leave paid in full?",
    "How many casual leave days do I get in a year?",
    "Can I take leave during my notice period?",
    "How are overtime hours compensated?",
    "Can I claim internet charges when working remotely?",
    "Do I need approval before booking a flight?",
    "How do I declare a conflict of interest?",
    "What is the process for reporting a security incident?",
)
# The eval runner's `pune_employee`: the first active employee of the Pune office by code.
PUNE_EMPLOYEE: Final = (
    "SELECT u.id, u.employee_id FROM app.users u JOIN app.employees e ON e.id = u.employee_id "
    "JOIN app.locations l ON l.id = e.location_id "
    "WHERE l.city = 'Pune' AND e.status = 'active' AND u.role = 'employee' AND u.is_active "
    "ORDER BY e.code LIMIT 1"
)


def askers_and_questions(company: Database) -> list[tuple[RequestContext, str]]:
    """The dev split's timed questions with their askers, or this module's until it is here."""
    people = persona_principals(company.owner_url)
    if not DEV_SPLIT.exists():
        askers = [user_context(people[Persona.PRIYA]), user_context(people[Persona.ARJUN])]
        return [(asker, question) for asker in askers for question in QUESTIONS]
    ((user_id, employee_id),) = fetch_all(company.owner_url, PUNE_EMPLOYEE)
    by_name = {persona.value: user_context(principal) for persona, principal in people.items()}
    by_name["pune_employee"] = user_context(Principal(user_id, employee_id, Role.EMPLOYEE))
    items = [
        json.loads(line) for line in DEV_SPLIT.read_text(encoding="utf-8").splitlines() if line
    ]
    return [
        (by_name[item["asker"]], item["question"]) for item in items if item["kind"] in TIMED_KINDS
    ]


async def test_retrieval_stays_under_250_ms_at_the_95th_percentile(
    company: Database, anchor: date
) -> None:
    asked = askers_and_questions(company)
    gateway = fake_gateway()
    timings: list[float] = []

    async with sessions_on(company.app_url) as sessions:
        # The first search opens the pool's connections and loads the vector library.
        first_asker, first_question = asked[0]
        await retrieve(
            sessions, first_asker, first_question, gateway=gateway, today=anchor, call=CALL
        )
        for asker, question in asked:
            started = time.perf_counter()
            found = await retrieve(
                sessions, asker, question, gateway=gateway, today=anchor, call=CALL
            )
            timings.append(time.perf_counter() - started)
            assert found.candidates, question

    # The split's 50 questions, or this module's 25 asked by each of two askers.
    assert len(timings) == (DEV_QUESTIONS if DEV_SPLIT.exists() else 2 * len(QUESTIONS))
    p95 = statistics.quantiles(timings, n=20, method="inclusive")[-1]
    assert p95 < budget(P95_SECONDS), f"p95 {p95 * 1000:.0f} ms"
