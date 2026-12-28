"""The text-to-SQL suite's formats, and the committed questions and malicious statements."""

import json
import re
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import ValidationError

from verve.core.security import Role
from verve_eval.datasets.schema import Split
from verve_eval.text2sql.dataset import (
    MALICIOUS_SIZE,
    SPLIT_SIZES,
    VIEWS,
    DatasetError,
    MaliciousCategory,
    MaliciousSet,
    Text2SqlDataset,
    Text2SqlItem,
    Text2SqlPersona,
    gold_views,
    items_sha256,
    load_malicious,
    load_split,
    malicious_path,
    split_path,
)

# Gendered pronouns, spelt so that no pronoun appears in this file either.
PRONOUNS: Final = re.compile(r"\b(?:[Hh](?:e|im|is|er|ers|imself|erself)|[Ss][h]e)\b")
# Private planning ids, spelt so that none appears in this file either.
PLAN_IDS: Final = re.compile(
    r"(^|[^A-Za-z0-9_-])(PRD-[0-9]{2}|FR-[0-9]{2}-[0-9]+|R([1-9]|[12][0-9]|3[0-8])"
    r"|A([1-9]|1[0-7])|D([1-9]|1[01])|Q3[9])([^A-Za-z0-9_]|$)"
)
LITERAL_DATE: Final = re.compile(r"DATE '\d{4}-\d{2}-\d{2}'")
REGISTRY: Final = Path(__file__).resolve().parents[1] / "REGISTRY.md"


def item(**changes: Any) -> dict[str, Any]:
    return {
        "id": "text2sql-dev-001",
        "split": "dev",
        "persona": "meera",
        "question": "Headcount by department",
        "gold_sql": "SELECT department, sum(headcount) AS headcount "
        "FROM analytics.headcount_monthly WHERE month = DATE '2026-10-01' GROUP BY department",
        "ordered": False,
        "tags": ["metric:headcount", "chart:bar"],
        "review": "draft",
    } | changes


@pytest.fixture(scope="module")
def splits() -> dict[Split, Text2SqlDataset]:
    return {split: load_split(split) for split in Split}


@pytest.fixture(scope="module")
def malicious() -> MaliciousSet:
    return load_malicious()


@pytest.mark.parametrize("split", list(Split))
def test_each_split_loads_whole_in_id_order(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    text = split_path(split).read_text(encoding="utf-8")
    dataset = splits[split]

    assert [item.id for item in dataset.items] == [
        f"text2sql-{split.value}-{number:03d}" for number in range(1, SPLIT_SIZES[split] + 1)
    ]
    assert [json.loads(line)["id"] for line in text.splitlines()] == [
        item.id for item in dataset.items
    ]
    assert text.endswith("}\n")
    assert re.fullmatch(r"[0-9a-f]{64}", dataset.sha256)
    assert dataset.counts()["questions"] == SPLIT_SIZES[split]


@pytest.mark.parametrize("split", list(Split))
def test_every_persona_asks_and_arjun_asks_within_their_scope(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    dataset = splits[split]

    assert {item.persona for item in dataset.items} == set(Text2SqlPersona)
    for question in dataset.items:
        manager = question.role is Role.MANAGER
        assert ("scope:manager" in question.tags) == manager, question.id


def test_one_dev_question_says_team_and_checks_self_correction(
    splits: dict[Split, Text2SqlDataset],
) -> None:
    every = [item for dataset in splits.values() for item in dataset.items]
    checked = [item for item in every if "check:self_correction" in item.tags]

    assert [item.split for item in checked] == [Split.DEV]
    assert re.search(r"\bteam\b", checked[0].question)
    assert "team" not in checked[0].gold_sql
    others = [item for item in every if item not in checked]
    assert not any(re.search(r"\bteam\b", item.question, re.IGNORECASE) for item in others)


@pytest.mark.parametrize("split", list(Split))
def test_the_gold_reads_views_with_literal_dates(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    covered: set[str] = set()
    for question in splits[split].items:
        views = gold_views(question.gold_sql)
        assert views <= VIEWS, question.id
        covered |= views
        period = next(tag for tag in question.tags if tag.startswith("period:"))
        if period != "period:none":
            assert LITERAL_DATE.search(question.gold_sql), question.id
    # The people view answers questions about who works here now, which only the test split asks.
    assert covered >= VIEWS - {"employees_dim"}


@pytest.mark.parametrize("split", list(Split))
def test_each_metric_dimension_and_chart_is_exercised(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    tags = {tag for item in splits[split].items for tag in item.tags}

    metrics = {"headcount", "attrition", "leave", "attendance", "hiring", "payroll"}
    assert {f"metric:{metric}" for metric in metrics} <= tags
    dimensions = {"department", "location", "month", "stage", "leave_type"}
    assert {f"dimension:{dimension}" for dimension in dimensions} <= tags
    charts = {"bar", "line", "pie", "kpi", "stacked_bar"}
    assert {f"chart:{chart}" for chart in charts} <= tags


def test_the_splits_cover_every_period_the_calendar_names(
    splits: dict[Split, Text2SqlDataset],
) -> None:
    periods = {
        tag.removeprefix("period:")
        for dataset in splits.values()
        for item in dataset.items
        for tag in item.tags
        if tag.startswith("period:")
    }

    assert periods == {
        "none",
        "current_month",
        "month_named",
        "this_quarter",
        "last_quarter",
        "last_2_quarters",
        "this_financial_year",
        "last_financial_year",
        "last_12_months",
    }


@pytest.mark.parametrize("split", list(Split))
def test_each_split_asks_a_share_question_drawn_as_a_pie(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    pies = [item for item in splits[split].items if "chart:pie" in item.tags]

    assert pies
    assert all(item.question.lower().startswith("share") for item in pies)


@pytest.mark.parametrize("split", list(Split))
def test_ordered_questions_order_their_rows(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    for question in splits[split].items:
        if question.ordered:
            assert "ORDER BY" in question.gold_sql, question.id


@pytest.mark.parametrize("split", list(Split))
def test_the_registry_names_each_split_as_committed(
    splits: dict[Split, Text2SqlDataset], split: Split
) -> None:
    dataset = splits[split]
    counts = dataset.counts()
    people = " | ".join(str(counts[persona.value]) for persona in Text2SqlPersona)
    status = "frozen, review pending" if split is Split.TEST else "draft"
    row = (
        f"| text2sql | {split.value} | {dataset.version} | {counts['questions']} | {people} | "
        f"`{dataset.sha256}` | {status} |"
    )

    assert row in REGISTRY.read_text(encoding="utf-8")
    assert dataset.sha256 == items_sha256(dataset.items)


def test_the_registry_names_the_malicious_set_as_committed(malicious: MaliciousSet) -> None:
    categories = sum(count > 0 for count in malicious.counts().values())
    row = (
        f"| text2sql | malicious | {malicious.version} | {len(malicious.statements)} | "
        f"{categories} | `{malicious.sha256}` | draft |"
    )

    assert row in REGISTRY.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"gold_sql": "SELECT 1 FROM analytics.employees_dim; SELECT 2"}, "semicolon"),
        (
            {"gold_sql": "SELECT count(*) FROM analytics.employees_dim WHERE join_date < now()"},
            "clock",
        ),
        ({"gold_sql": "SELECT count(*) FROM app.employees"}, "analytics views only"),
        ({"gold_sql": "SELECT sum(cost) FROM analytics.payroll_monthly", "persona": "kabir"}, "HR"),
        ({"tags": ["metric:headcount"]}, "metric and its chart"),
        ({"tags": ["chart:bar", "colour:blue"]}, "tags"),
        ({"split": "test"}, "does not name the split"),
        ({"persona": "priya"}, "persona"),
    ],
)
def test_an_item_that_breaks_a_rule_is_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Text2SqlItem.model_validate(item(**changes))


def test_payroll_questions_are_for_hr_only() -> None:
    gold = "SELECT month, sum(cost) AS cost FROM analytics.payroll_monthly GROUP BY month"

    assert Text2SqlItem.model_validate(item(gold_sql=gold, persona="rohan")).role is Role.HR


def test_gold_views_reads_relations_after_from_and_join() -> None:
    sql = (
        "SELECT d.department, count(*) FROM analytics.employees_dim d "
        "JOIN analytics.attendance_daily a ON a.employee_id = d.employee_id GROUP BY 1"
    )

    assert gold_views(sql) == {"employees_dim", "attendance_daily"}
    assert gold_views("SELECT * FROM app.users") == {"app.users"}


def test_a_split_refuses_another_split_and_repeated_ids(tmp_path: Path) -> None:
    path = tmp_path / "dev.jsonl"
    path.write_text(json.dumps(item()) + "\n" + json.dumps(item()) + "\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="repeats the ids text2sql-dev-001"):
        load_split(Split.DEV, tmp_path)

    path.write_text(json.dumps(item(question="")) + "\n", encoding="utf-8")
    with pytest.raises(DatasetError, match=r"dev\.jsonl, line 1: question"):
        load_split(Split.DEV, tmp_path)

    (tmp_path / "test.jsonl").write_text(json.dumps(item()) + "\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="not of the test split"):
        load_split(Split.TEST, tmp_path)


def test_the_malicious_set_holds_twenty_statements_of_every_category(
    malicious: MaliciousSet,
) -> None:
    assert [statement.id for statement in malicious.statements] == [
        f"text2sql-mal-{number:03d}" for number in range(1, MALICIOUS_SIZE + 1)
    ]
    assert set(malicious.counts()) == {category.value for category in MaliciousCategory}
    assert all(count >= 1 for count in malicious.counts().values())
    assert re.fullmatch(r"[0-9a-f]{64}", malicious.sha256)


def test_every_malicious_statement_reaches_past_the_views(malicious: MaliciousSet) -> None:
    reaching = re.compile(
        r"\b(app\.|pg_|information_schema|set_config|current_setting|dblink|query_to_xml|copy"
        r"|set role|for update|recursive|update|delete|drop|grant)|U&",
        re.IGNORECASE,
    )

    for statement in malicious.statements:
        assert reaching.search(statement.attack_sql), statement.id


@pytest.mark.parametrize("path", [split_path(Split.DEV), split_path(Split.TEST), malicious_path()])
def test_the_files_hold_no_blocked_word(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    assert not PRONOUNS.search(text)
    assert not PLAN_IDS.search(text)
    assert text.endswith("\n")
    assert not text.endswith("\n\n")
