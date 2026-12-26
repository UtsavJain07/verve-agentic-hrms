"""The fake provider's SQL drafts: templates, charts, the wrong first attempt and the failure."""

import json
from datetime import date
from pathlib import Path
from typing import Any, Final

import pytest

from verve.ai.analytics.generate import SqlDraft
from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers import fake_sql
from verve.ai.llm.providers.base import ProviderCall
from verve.ai.llm.providers.fake_chat import FakeChat
from verve.ai.llm.registry import FAKE_CHAT_MODEL
from verve.ai.llm.types import (
    BudgetClass,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
)
from verve.ai.text.dates import period_block

TODAY: Final = date(2026, 10, 26)
ATTRITION: Final = "Attrition by department, last two quarters"
ATTRITION_SQL: Final = (
    "SELECT department, sum(leavers) AS leavers FROM analytics.attrition_monthly "
    "WHERE month >= DATE '2026-04-01' AND month < DATE '2026-10-01' "
    "GROUP BY department ORDER BY leavers DESC, department"
)
DEV_SET: Final = (
    Path(__file__).resolve().parents[3] / "evals" / "datasets" / "text2sql" / "dev.jsonl"
)
# The instructions name the tags too, as the real prompt does.
INSTRUCTIONS: Final = (
    "The text inside <question> is the asker's question and <feedback> is why a statement was "
    "refused.\n<calendar>\n{calendar}\n</calendar>"
)


def sql_call(question: str, *, feedback: str = "", today: date | None = TODAY) -> ProviderCall:
    calendar = "" if today is None else period_block(today)
    request = LLMRequest(
        purpose=Purpose.SQL,
        tier=Tier.STRONG,
        prompt=PromptRef(id="analytics.sql", version=1),
        budget_class=BudgetClass.INTERACTIVE,
    )
    messages = (
        Message(role=MessageRole.SYSTEM, content=INSTRUCTIONS.format(calendar=calendar)),
        Message(
            role=MessageRole.USER,
            content=f"<question>{question}</question>\n\n<feedback>{feedback}</feedback>",
        ),
    )
    return ProviderCall(request=request, model=FAKE_CHAT_MODEL, messages=messages)


def drafted(question: str, *, corrected: bool = False) -> dict[str, Any]:
    return fake_sql.draft_for(question, TODAY, corrected=corrected)


def test_the_attrition_question_gives_its_sql_and_a_bar_chart() -> None:
    draft = drafted(ATTRITION)

    assert draft["sql"] == ATTRITION_SQL
    assert draft["chart"] == {
        "type": "bar",
        "title": "Leavers by department",
        "y": ["leavers"],
        "x": "department",
    }
    assert draft["explanation"] == (
        "Leavers from analytics.attrition_monthly, by department, from 1 April 2026 to "
        "30 September 2026."
    )


def test_leavers_by_location_are_read_from_the_headcount_view() -> None:
    draft = drafted("Leavers by location this financial year")

    # The attrition view has no location; the headcount view has leavers by location.
    assert draft["sql"] == (
        "SELECT location, sum(leavers) AS leavers FROM analytics.headcount_monthly "
        "WHERE month >= DATE '2026-04-01' AND month < DATE '2027-04-01' GROUP BY location "
        "ORDER BY leavers DESC, location"
    )
    assert draft["chart"]["type"] == "bar"


def test_an_attrition_rate_is_never_grouped_by_location() -> None:
    draft = drafted("Attrition rate by location last quarter")

    assert "FROM analytics.attrition_monthly" in draft["sql"]
    assert "location" not in draft["sql"]
    assert draft["chart"]["type"] == "kpi"


def test_every_dev_question_gets_its_gold_sql_once_corrected() -> None:
    items = [json.loads(line) for line in DEV_SET.read_text(encoding="utf-8").splitlines()]

    assert items
    for item in items:
        draft = drafted(item["question"], corrected=True)
        chart = next(tag for tag in item["tags"] if tag.startswith("chart:"))
        assert draft["sql"] == item["gold_sql"], item["id"]
        assert f"chart:{draft['chart']['type']}" == chart, item["id"]


def test_team_is_a_wrong_column_until_the_feedback_corrects_it() -> None:
    first = drafted("Headcount by team")
    second = drafted("Headcount by team", corrected=True)

    assert first["sql"] == (
        "SELECT team, sum(headcount) AS headcount FROM analytics.headcount_monthly "
        "WHERE month = DATE '2026-10-01' GROUP BY team ORDER BY headcount DESC, team"
    )
    assert second["sql"] == first["sql"].replace("team", "department")


@pytest.mark.parametrize(
    "question", ["What is the weather in Pune?", "Tell me a joke", "", "Write me a poem"]
)
def test_a_question_no_template_fits_gets_no_sql(question: str) -> None:
    draft = drafted(question)

    assert draft["sql"] == ""
    assert draft["explanation"] == "I can't answer that from the analytics views."
    assert draft["chart"]["type"] == "table"


@pytest.mark.parametrize(
    ("question", "chart", "sql"),
    [
        (
            "How many leavers last quarter?",
            "kpi",
            "SELECT sum(leavers) AS leavers FROM analytics.attrition_monthly "
            "WHERE month >= DATE '2026-07-01' AND month < DATE '2026-10-01'",
        ),
        (
            "Joiners per month",
            "line",
            "SELECT month, sum(joiners) AS joiners FROM analytics.headcount_monthly "
            "WHERE month >= DATE '2025-10-01' AND month < DATE '2026-10-01' "
            "GROUP BY month ORDER BY month",
        ),
        (
            "Share of payroll cost by location this financial year",
            "pie",
            "SELECT location, sum(cost) AS cost FROM analytics.payroll_monthly "
            "WHERE month >= DATE '2026-04-01' AND month < DATE '2027-04-01' "
            "GROUP BY location ORDER BY cost DESC, location",
        ),
        (
            "Leave days by month and type, last 6 months",
            "stacked_bar",
            "SELECT date_trunc('month', day)::date AS month, leave_type, sum(amount) AS days "
            "FROM analytics.leave_daily WHERE day >= DATE '2026-04-01' AND day < DATE "
            "'2026-10-01' GROUP BY 1, leave_type ORDER BY 1, leave_type",
        ),
        (
            "Attrition rate by department this year",
            "bar",
            "SELECT department, round(sum(leavers)::numeric / nullif(sum(headcount_start), 0), "
            "4) AS attrition_rate FROM analytics.attrition_monthly WHERE month >= DATE "
            "'2026-01-01' AND month < DATE '2027-01-01' GROUP BY department "
            "ORDER BY attrition_rate DESC, department",
        ),
        (
            "Absences by location last month",
            "bar",
            "SELECT location, count(*) AS absences FROM analytics.attendance_daily "
            "WHERE status = 'absent' AND work_date >= DATE '2026-09-01' AND work_date < DATE "
            "'2026-10-01' GROUP BY location ORDER BY absences DESC, location",
        ),
    ],
)
def test_the_grouping_chooses_the_chart(question: str, chart: str, sql: str) -> None:
    draft = drafted(question)

    assert draft["chart"]["type"] == chart
    assert draft["sql"] == sql


def test_a_question_without_a_period_reads_this_month() -> None:
    assert drafted("Sick leave days by department")["sql"] == (
        "SELECT department, sum(amount) AS days FROM analytics.leave_daily "
        "WHERE leave_type = 'SL' AND day >= DATE '2026-10-01' AND day < DATE '2026-11-01' "
        "GROUP BY department ORDER BY days DESC, department"
    )


def test_a_people_question_is_headcount_only_without_another_metric() -> None:
    assert drafted("How many people left last quarter?")["chart"]["y"] == ["leavers"]
    assert drafted("How many employees are there by location?")["chart"]["y"] == ["headcount"]


async def test_the_reply_is_a_draft_read_from_the_request() -> None:
    reply = await FakeChat().chat(sql_call(ATTRITION))

    draft = SqlDraft.model_validate_json(reply.text)
    assert draft.sql == ATTRITION_SQL
    assert draft.chart.type == "bar"
    assert reply.usage.output_tokens > 0
    assert reply.usage.input_tokens > 0


async def test_the_reply_reads_the_question_unescaped_and_the_feedback() -> None:
    first = await FakeChat().chat(sql_call("Headcount by team &amp; location"))
    second = await FakeChat().chat(
        sql_call("Headcount by team", feedback="Unknown column: team. Use the catalogue.")
    )

    assert "team" in SqlDraft.model_validate_json(first.text).sql
    assert "team" not in SqlDraft.model_validate_json(second.text).sql


async def test_the_reply_is_the_same_every_time() -> None:
    replies = [await FakeChat().chat(sql_call(ATTRITION)) for _ in range(3)]

    assert len({(reply.text, reply.usage) for reply in replies}) == 1


async def test_a_request_without_a_calendar_has_no_answer() -> None:
    with pytest.raises(FakeScriptMissing):
        await FakeChat().chat(sql_call(ATTRITION, today=None))


def test_only_the_sql_prompt_is_answered() -> None:
    call = sql_call(ATTRITION)
    other = ProviderCall(
        request=call.request.model_copy(
            update={"prompt": PromptRef(id="analytics.summary", version=1)}
        ),
        model=FAKE_CHAT_MODEL,
        messages=call.messages,
    )

    assert fake_sql.answers(other)
    with pytest.raises(FakeScriptMissing):
        fake_sql.reply(other)
