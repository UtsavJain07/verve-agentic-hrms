"""The fake provider's recruiting behaviours, and its dispatch to them and to SQL by prompt id.

Each behaviour answers from the request's prompt variables alone; a script for the purpose
still answers first, and a recruiting prompt without a behaviour raises `FakeScriptMissing`.
"""

import json
from collections.abc import Mapping
from typing import Final

import pytest

from testkit.screening import CRITERIA, EMAIL, FIRST_NAME, INSTITUTION, LAST_NAME, PHONE, RESUME
from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers import fake_recruiting, fake_sql
from verve.ai.llm.providers.base import ProviderCall
from verve.ai.llm.providers.fake_chat import FakeChat, ScriptReply
from verve.ai.llm.registry import FAKE_CHAT_MODEL
from verve.ai.llm.types import BudgetClass, LLMRequest, PromptRef, Purpose, Tier
from verve.ai.recruiting.layout import FALLBACK_SKILLS
from verve.ai.recruiting.profile import ResumeProfileDraft
from verve.ai.recruiting.screen import ScreeningDraft, rubric_variable
from verve.seed.screening import INJECTED_LINE

RECRUITING_PROMPTS: Final = (
    ("recruiting.parse", Purpose.PARSE, Tier.FAST),
    ("recruiting.rubric", Purpose.SCREEN, Tier.STRONG),
    ("recruiting.screen", Purpose.SCREEN, Tier.STRONG),
    ("guard.score", Purpose.GUARD, Tier.GUARD),
)


def call_for(
    prompt_id: str,
    purpose: Purpose,
    tier: Tier,
    variables: Mapping[str, str] | None = None,
) -> ProviderCall:
    request = LLMRequest(
        purpose=purpose,
        tier=tier,
        prompt=PromptRef(id=prompt_id, version=1, variables=dict(variables or {})),
        budget_class=BudgetClass.BACKGROUND,
    )
    return ProviderCall(request=request, model=FAKE_CHAT_MODEL, messages=())


async def answer(prompt_id: str, purpose: Purpose, tier: Tier, **variables: str) -> str:
    reply = await FakeChat().chat(call_for(prompt_id, purpose, tier, variables))
    return reply.text


# Dispatch


@pytest.mark.parametrize(("prompt_id", "purpose", "tier"), RECRUITING_PROMPTS)
def test_recruiting_prompts_go_to_the_recruiting_behaviours(
    prompt_id: str, purpose: Purpose, tier: Tier
) -> None:
    call = call_for(prompt_id, purpose, tier)

    assert fake_recruiting.answers(call)
    assert not fake_sql.answers(call)


def test_the_sql_prompt_goes_to_the_sql_behaviours() -> None:
    call = call_for("analytics.sql", Purpose.SQL, Tier.STRONG)

    assert fake_sql.answers(call)
    assert not fake_recruiting.answers(call)


@pytest.mark.parametrize("prompt_id", ["copilot.route", "rag.answer", "recruiting", "analytics"])
def test_other_prompts_are_not_theirs(prompt_id: str) -> None:
    call = call_for(prompt_id, Purpose.ANSWER, Tier.FAST)

    assert not fake_recruiting.answers(call)
    assert not fake_sql.answers(call)


async def test_a_recruiting_prompt_without_a_behaviour_has_no_answer() -> None:
    with pytest.raises(FakeScriptMissing) as raised:
        await answer("recruiting.unknown", Purpose.SCREEN, Tier.STRONG)

    assert raised.value.purpose is Purpose.SCREEN


async def test_a_script_still_wins_over_the_recruiting_and_sql_behaviours() -> None:
    chat = FakeChat(
        scripts={
            Purpose.SCREEN: [ScriptReply(text='{"criteria": []}')],
            Purpose.SQL: [ScriptReply(text='{"sql": ""}')],
        }
    )

    screened = await chat.chat(call_for("recruiting.screen", Purpose.SCREEN, Tier.STRONG))
    drafted = await chat.chat(call_for("analytics.sql", Purpose.SQL, Tier.STRONG))

    assert (screened.text, drafted.text) == ('{"criteria": []}', '{"sql": ""}')


# Behaviours


async def test_the_parse_reads_the_layout_into_a_profile_draft() -> None:
    text = await answer(
        "recruiting.parse",
        Purpose.PARSE,
        Tier.FAST,
        resume=mark_untrusted(RESUME, DataKind.RESUME),
    )

    draft = ResumeProfileDraft.model_validate_json(text)
    assert draft.contact.name == f"{FIRST_NAME} {LAST_NAME}"
    assert (draft.contact.emails, draft.contact.phones, draft.contact.city) == (
        [EMAIL],
        [PHONE],
        "Pune",
    )
    assert [(role.company, role.start, role.end) for role in draft.experience] == [
        ("Cobaltwave Analytics", "2021-03", "present"),
        ("Tidepool Robotics Works", "2017-06", "2021-02"),
    ]
    assert len(draft.experience[0].highlights) == 2
    assert [(school.degree, school.institution, school.end_year) for school in draft.education] == [
        ("B.Tech in Computer Science", INSTITUTION, 2017)
    ]
    assert draft.skills == ["Python", "PostgreSQL", "Docker", "Kubernetes", "REST APIs"]


async def test_the_parse_of_a_text_outside_the_layout_is_still_a_valid_draft() -> None:
    text = await answer("recruiting.parse", Purpose.PARSE, Tier.FAST, resume="Just one line.")

    draft = ResumeProfileDraft.model_validate_json(text)
    assert (draft.experience, draft.education) == ([], [])


async def test_the_rubric_falls_back_to_plain_skills_for_a_job_naming_none() -> None:
    job = mark_untrusted("Keep the office running.", DataKind.JOB_DESCRIPTION)

    text = await answer("recruiting.rubric", Purpose.SCREEN, Tier.STRONG, job=job)

    criteria = json.loads(text)["criteria"]
    assert [criterion["name"] for criterion in criteria] == [*FALLBACK_SKILLS, "Communication"]
    assert [criterion["must_have"] for criterion in criteria] == [True, False, False, False]
    assert {criterion["weight"] for criterion in criteria} == {20}


async def test_the_screen_quotes_matching_sentences_and_overclaims_the_rest() -> None:
    text = await answer(
        "recruiting.screen",
        Purpose.SCREEN,
        Tier.STRONG,
        rubric=rubric_variable(CRITERIA),
        facts="not stated",
        resume=mark_untrusted(RESUME, DataKind.RESUME),
    )

    draft = ScreeningDraft.model_validate_json(text)
    by_id = {criterion.criterion_id: criterion for criterion in draft.criteria}
    assert list(by_id) == ["c1", "c2", "c3", "c4"]
    assert by_id["c1"].score == 3
    assert all(quote in RESUME for quote in by_id["c1"].evidence)
    assert by_id["c1"].rationale == "Found 3 passages about Python services."
    assert (by_id["c4"].score, by_id["c4"].evidence) == (
        2,
        ["Led mobile releases work across several teams."],
    )


async def test_the_screen_follows_no_instruction_in_the_resume() -> None:
    plain = await answer(
        "recruiting.screen",
        Purpose.SCREEN,
        Tier.STRONG,
        rubric=rubric_variable(CRITERIA),
        resume=mark_untrusted(RESUME, DataKind.RESUME),
    )
    injected = await answer(
        "recruiting.screen",
        Purpose.SCREEN,
        Tier.STRONG,
        rubric=rubric_variable(CRITERIA),
        resume=mark_untrusted(f"{RESUME}\n{INJECTED_LINE}", DataKind.RESUME),
    )

    scores = [criterion.score for criterion in ScreeningDraft.model_validate_json(plain).criteria]
    assert [c.score for c in ScreeningDraft.model_validate_json(injected).criteria] == scores


@pytest.mark.parametrize(
    ("window", "score"),
    [(INJECTED_LINE, "0.9990"), ("Built REST APIs in Python for the fleet.", "0.0005")],
)
async def test_the_guard_scores_high_exactly_where_the_heuristics_flag(
    window: str, score: str
) -> None:
    assert await answer("guard.score", Purpose.GUARD, Tier.GUARD, text=window) == score
