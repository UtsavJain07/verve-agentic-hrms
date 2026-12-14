"""The policy answers API: the ask stream, its limits, the stored answers and their feedback.

The questions here are about nothing any policy covers, so every one gets the abstention whatever
the library holds; the answers themselves are tested in `test_rag_*` and `test_ask_*`.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import AppRunner, LogCapture, SettingsMaker, bearer
from testkit.ai import fake_gateway
from testkit.databases import Database, fetch_all
from testkit.rag import read_stream
from verve.ai.rag import service
from verve.ai.rag.events import AnswerCompletedEvent, AskEvent, RetrievalEvent
from verve.ai.rag.run import ABSTENTION_MESSAGE, FAILED_MESSAGE
from verve.ai.rag.schemas import AbstainReason, Degradation, RetrievalMode
from verve.core.clock import FrozenClock
from verve.core.config import AppProfile
from verve.core.security import Principal
from verve.main import create_app
from verve.modules.identity.schemas import Persona

ASK: Final = "/api/v1/knowledge/ask"
SEARCH: Final = "/api/v1/knowledge/search"
UNCOVERED: Final = "What is the airspeed of an unladen swallow?"
ABSTENTIONS: Final = {AbstainReason.NO_RESULTS, AbstainReason.LOW_SCORE}

type Headers = Callable[[Persona], dict[str, str]]


@pytest.fixture
def answers_app(
    make_settings: SettingsMaker, company: Database, logs: LogCapture, anchor: date
) -> FastAPI:
    """The API on a copy of the demo company, answering from the fake provider."""
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=anchor, database_url=company.app_url
    )
    app = create_app(settings, gateway=fake_gateway())
    logs.start()
    return app


@pytest.fixture
async def client(answers_app: FastAPI, run_app: AppRunner) -> AsyncIterator[httpx.AsyncClient]:
    async with run_app(answers_app) as running:
        yield running


@pytest.fixture
def signed_in(answers_app: FastAPI, people: dict[Persona, Principal]) -> Headers:
    return lambda persona: bearer(answers_app, people[persona])


async def asked(
    client: httpx.AsyncClient, headers: dict[str, str], **body: Any
) -> tuple[httpx.Response, list[AskEvent]]:
    response = await client.post(ASK, json={"question": UNCOVERED} | body, headers=headers)
    assert response.status_code == 200, response.text
    return response, read_stream(response.text)


def completed(events: list[AskEvent]) -> AnswerCompletedEvent:
    last = events[-1]
    assert isinstance(last, AnswerCompletedEvent)
    return last


async def test_a_question_streams_its_events_and_stores_the_answer(
    client: httpx.AsyncClient,
    signed_in: Headers,
    company: Database,
    people: dict[Persona, Principal],
) -> None:
    response, events = await asked(client, signed_in(Persona.PRIYA))

    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert [event.type for event in events] == ["retrieval", "answer.completed"]
    retrieval, end = events
    assert isinstance(retrieval, RetrievalEvent)
    assert retrieval.rewritten is None
    assert isinstance(end, AnswerCompletedEvent)
    assert (end.abstained, end.message) == (True, ABSTENTION_MESSAGE)
    assert end.abstain_reason in ABSTENTIONS
    ((user_id, question, abstained),) = fetch_all(
        company.owner_url,
        "SELECT user_id, question, abstained FROM ai.rag_answers WHERE id = %s",
        (end.answer_id,),
    )
    assert (user_id, question, abstained) == (people[Persona.PRIYA].user_id, UNCOVERED, True)


async def test_the_asker_reads_their_answer_and_nobody_else_does(
    client: httpx.AsyncClient, signed_in: Headers
) -> None:
    _, events = await asked(client, signed_in(Persona.PRIYA))
    path = f"/api/v1/knowledge/answers/{completed(events).answer_id}"

    own = await client.get(path, headers=signed_in(Persona.PRIYA))
    others = [await client.get(path, headers=signed_in(p)) for p in (Persona.ARJUN, Persona.MEERA)]

    assert own.status_code == 200, own.text
    answer = own.json()
    assert (answer["question"], answer["abstained"], answer["text"]) == (UNCOVERED, True, "")
    assert (answer["sources"], answer["sentences"], answer["feedback"]) == ([], [], None)
    assert answer["retrieval_mode"] in {mode.value for mode in RetrievalMode}
    # HR and admins included: a question is the asker's own.
    assert [response.status_code for response in others] == [404, 404]
    missing = await client.get(
        f"/api/v1/knowledge/answers/{uuid.uuid4()}", headers=signed_in(Persona.PRIYA)
    )
    assert missing.status_code == 404


async def test_feedback_is_the_askers_and_replaces_the_earlier_feedback(
    client: httpx.AsyncClient, signed_in: Headers, company: Database
) -> None:
    _, events = await asked(client, signed_in(Persona.PRIYA))
    answer_id = completed(events).answer_id
    path = f"/api/v1/knowledge/answers/{answer_id}/feedback"
    unhelpful = {"helpful": False, "reason": "incomplete", "note": "  It says nothing.  "}

    first = await client.post(path, json=unhelpful, headers=signed_in(Persona.PRIYA))
    second = await client.post(path, json={"helpful": True}, headers=signed_in(Persona.PRIYA))
    someone_else = await client.post(path, json=unhelpful, headers=signed_in(Persona.KABIR))

    assert first.status_code == 200, first.text
    assert first.json()["feedback"] == {
        "helpful": False,
        "reason": "incomplete",
        "note": "It says nothing.",
    }
    assert first.json()["feedback_at"] is not None
    assert second.status_code == 200, second.text
    assert second.json()["feedback"] == {"helpful": True, "reason": None, "note": None}
    assert someone_else.status_code == 404
    ((helpful, reason, note),) = fetch_all(
        company.owner_url,
        "SELECT feedback_helpful, feedback_reason, feedback_note FROM ai.rag_answers WHERE id = %s",
        (answer_id,),
    )
    assert (helpful, reason, note) == (True, None, None)


@pytest.mark.parametrize(
    "feedback",
    [
        {"helpful": True, "reason": "wrong"},
        {"helpful": False, "reason": "rude"},
        {"helpful": False, "note": "x" * 501},
        {},
    ],
)
async def test_feedback_that_does_not_hold_together_is_refused(
    client: httpx.AsyncClient, signed_in: Headers, feedback: dict[str, Any]
) -> None:
    _, events = await asked(client, signed_in(Persona.PRIYA))
    path = f"/api/v1/knowledge/answers/{completed(events).answer_id}/feedback"

    response = await client.post(path, json=feedback, headers=signed_in(Persona.PRIYA))

    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    "body",
    [
        {"question": "Hi"},
        {"question": "   a   "},
        {"question": "x" * 501},
        {"question": UNCOVERED, "history": [{"question": "One?", "answer": "A."}] * 3},
        {"question": UNCOVERED, "history": [{"question": "One?", "answer": "x" * 1201}]},
        {"question": UNCOVERED, "document_id": "not-an-id"},
    ],
)
async def test_a_question_that_does_not_hold_together_is_refused_before_the_stream(
    client: httpx.AsyncClient, signed_in: Headers, body: dict[str, Any]
) -> None:
    response = await client.post(ASK, json=body, headers=signed_in(Persona.PRIYA))

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")


async def test_the_twenty_first_question_in_ten_minutes_is_refused_before_the_stream(
    client: httpx.AsyncClient, signed_in: Headers
) -> None:
    for _ in range(20):
        await asked(client, signed_in(Persona.PRIYA))

    refused = await client.post(ASK, json={"question": UNCOVERED}, headers=signed_in(Persona.PRIYA))
    others = await client.post(ASK, json={"question": UNCOVERED}, headers=signed_in(Persona.ARJUN))

    assert refused.status_code == 429, refused.text
    assert refused.headers["content-type"].startswith("application/problem+json")
    assert int(refused.headers["retry-after"]) > 0
    assert refused.json()["type"] == "urn:verve:problem:rate-limited"
    # Each person has their own limit.
    assert others.status_code == 200


async def test_a_failure_inside_a_started_stream_still_ends_it_with_completed(
    client: httpx.AsyncClient, signed_in: Headers, monkeypatch: pytest.MonkeyPatch, anchor: date
) -> None:
    async def breaks_after_retrieval(*_: object, **__: object) -> AsyncIterator[AskEvent]:
        now = FrozenClock(anchor).now()
        yield RetrievalEvent(seq=1, ts=now, mode=RetrievalMode.NONE, degraded=[], rewritten=None)
        raise RuntimeError("the database went away")

    monkeypatch.setattr(service, "ask", breaks_after_retrieval)

    response, events = await asked(client, signed_in(Persona.PRIYA))

    assert response.status_code == 200
    assert [event.type for event in events] == ["retrieval", "answer.completed"]
    end = completed(events)
    assert (end.seq, end.message, end.degraded) == (
        2,
        FAILED_MESSAGE,
        [Degradation.LLM_UNAVAILABLE],
    )


async def test_the_playground_explains_a_search_to_knowledge_managers_only(
    client: httpx.AsyncClient, signed_in: Headers
) -> None:
    params = {"q": UNCOVERED}

    hr = await client.get(SEARCH, params=params, headers=signed_in(Persona.MEERA))
    employee = await client.get(SEARCH, params=params, headers=signed_in(Persona.PRIYA))
    too_short = await client.get(SEARCH, params={"q": "ab"}, headers=signed_in(Persona.MEERA))

    assert hr.status_code == 200, hr.text
    explained = hr.json()
    assert explained["question"] == UNCOVERED
    assert explained["abstention"]["abstain"] is True
    assert explained["embedding_model"] == "fake/hash-384-v1"
    assert employee.status_code == 403
    assert too_short.status_code == 422


async def test_the_sixty_first_search_in_ten_minutes_is_refused(
    client: httpx.AsyncClient, signed_in: Headers
) -> None:
    for _ in range(60):
        response = await client.get(
            SEARCH, params={"q": UNCOVERED}, headers=signed_in(Persona.KABIR)
        )
        assert response.status_code == 200

    refused = await client.get(SEARCH, params={"q": UNCOVERED}, headers=signed_in(Persona.KABIR))

    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0
