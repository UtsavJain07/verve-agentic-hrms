"""The text-to-SQL runner without a database: what it asks, what it grades, what it counts.

The validator, the executor and `answer_question` are stood in for here; their behaviour is
tested where they are built, and the suite on a seeded company in the integration tests.
"""

import datetime as dt
import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any, cast

import pytest

from verve.ai.analytics.answer import AnalyticsDeps, AnalyticsOutcome
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.charts import ChartSpec, ChartType, ColumnKind, ResultCell, ResultColumn
from verve.ai.analytics.execute import ExecutionError, ExecutionFailure, ResultSet
from verve.ai.analytics.models import AnalyticsQueryChannel, AnalyticsQueryStatus
from verve.ai.analytics.validate import SqlRejection, ValidatedSql
from verve.core.context import RequestContext
from verve.core.security import Principal, Role
from verve_eval.datasets.schema import Split
from verve_eval.live.hooks import LiveHooks, live_hooks
from verve_eval.rag.runner import RunMode
from verve_eval.text2sql import runner
from verve_eval.text2sql.dataset import (
    Text2SqlItem,
    Text2SqlPersona,
    load_malicious,
    load_split,
)
from verve_eval.text2sql.metrics import (
    EscapeOutcome,
    EscapeResult,
    QuestionResult,
    escape_row,
    question_row,
    summarise,
    text2sql_categories,
    text2sql_metrics,
)
from verve_eval.text2sql.runner import (
    ESCAPE_PERSONA,
    Analytics,
    Text2SqlRunOptions,
    check_options,
    escape_result,
    only_items,
    run_escapes,
    run_question,
)

ANCHOR = date(2026, 10, 26)
ROLES = {
    Text2SqlPersona.MEERA: Role.HR,
    Text2SqlPersona.ROHAN: Role.HR,
    Text2SqlPersona.KABIR: Role.ADMIN,
    Text2SqlPersona.ARJUN: Role.MANAGER,
}
COLUMNS = (ResultColumn(name="department", kind=ColumnKind.TEXT),)
ROWS: tuple[tuple[ResultCell, ...], ...] = (("Engineering", 52), ("Sales", 20))


def options(split: Split, mode: RunMode) -> Text2SqlRunOptions:
    return Text2SqlRunOptions(split=split, mode=mode, anchor=ANCHOR, code_tree="0" * 40)


def analytics() -> Analytics:
    # Nothing here reaches a database: the functions that would are stood in for.
    deps = AnalyticsDeps(
        sessions=cast("Any", None),
        analytics_sessions=cast("Any", "analytics sessions"),
        gateway=cast("Any", None),
        clock=cast("Any", None),
        catalogue=Catalogue(),
    )
    askers = {
        persona: Principal(uuid.uuid4(), uuid.uuid4(), role) for persona, role in ROLES.items()
    }
    return Analytics(deps=deps, askers=askers, today=ANCHOR)


def outcome(
    status: AnalyticsQueryStatus, rows: Sequence[tuple[ResultCell, ...]] = (), attempts: int = 1
) -> AnalyticsOutcome:
    width = len(rows[0]) if rows else 2
    return AnalyticsOutcome(
        id=None,
        question="Headcount by department",
        status=status,
        sql="SELECT department, sum(headcount) FROM analytics.headcount_monthly GROUP BY 1",
        explanation=None,
        chart=ChartSpec(type=ChartType.BAR, title="Headcount", x="department", y=["count"]),
        columns=tuple(ResultColumn(name=f"c{n}", kind=ColumnKind.TEXT) for n in range(width)),
        rows=tuple(rows),
        row_count=len(rows),
        attempts=attempts,
        flags=frozenset(),
        views=("headcount_monthly",),
        problem=None,
    )


def result_set(rows: Sequence[tuple[ResultCell, ...]]) -> ResultSet:
    return ResultSet(columns=COLUMNS * 2, rows=tuple(rows), row_count=len(rows), elapsed_ms=3)


def validated(sql: str) -> ValidatedSql:
    return ValidatedSql(
        sql=sql, views=("headcount_monthly",), columns=(), limit=1000, clamped=False
    )


@pytest.fixture
def question() -> Text2SqlItem:
    return load_split(Split.DEV).items[8]


def test_a_frozen_split_is_never_run_live_nor_recorded() -> None:
    for mode in (RunMode.LIVE, RunMode.RECORD):
        with pytest.raises(ValueError, match="frozen"):
            check_options(options(Split.TEST, mode))
    check_options(options(Split.TEST, RunMode.FAKE))
    check_options(options(Split.DEV, RunMode.LIVE))


def test_only_keeps_the_questions_named_and_refuses_unknown_ones() -> None:
    dev = load_split(Split.DEV)

    kept = only_items(dev, ["text2sql-dev-003", "text2sql-dev-001"])

    assert [item.id for item in kept.items] == ["text2sql-dev-001", "text2sql-dev-003"]
    assert kept.sha256 == dev.sha256
    assert only_items(dev, []) is dev
    with pytest.raises(ValueError, match="text2sql-dev-999"):
        only_items(dev, ["text2sql-dev-999"])


async def test_a_question_is_asked_and_its_gold_run_as_its_persona(
    question: Text2SqlItem, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = analytics()
    asked: list[tuple[Principal, str, AnalyticsQueryChannel]] = []
    checked: list[tuple[str, Role]] = []
    contexts: list[RequestContext] = []

    async def answer_question(
        deps: AnalyticsDeps, principal: Principal, text: str, *, channel: AnalyticsQueryChannel
    ) -> AnalyticsOutcome:
        del deps
        asked.append((principal, text, channel))
        return outcome(AnalyticsQueryStatus.ANSWERED, [(52, "Engineering"), (20, "Sales")])

    def validate_sql(sql: str, catalogue: Catalogue, *, role: Role) -> ValidatedSql:
        del catalogue
        checked.append((sql, role))
        return validated(sql)

    async def run_validated(
        sessions: Any, context: RequestContext, statement: ValidatedSql, *, today: dt.date
    ) -> ResultSet:
        assert (sessions, statement.sql, today) == ("analytics sessions", question.gold_sql, ANCHOR)
        contexts.append(context)
        return result_set(ROWS)

    monkeypatch.setattr(runner, "answer_question", answer_question)
    monkeypatch.setattr(runner, "validate_sql", validate_sql)
    monkeypatch.setattr(runner, "run_validated", run_validated)

    result = await run_question(run, question)

    arjun = run.askers[Text2SqlPersona.ARJUN]
    assert question.persona is Text2SqlPersona.ARJUN
    assert asked == [(arjun, question.question, AnalyticsQueryChannel.EVAL)]
    assert [role for _, role in checked] == [Role.MANAGER, Role.MANAGER]
    assert [context.principal for context in contexts] == [arjun]
    assert (result.verdict, result.valid_sql, result.rejection) == ("correct", True, None)
    assert (result.rows, result.gold_rows, result.chart) == (2, 2, "bar")
    assert result.latency_ms >= 0


async def test_a_gold_that_does_not_run_leaves_the_question_ungraded(
    question: Text2SqlItem, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def answer_question(*_args: Any, **_kwargs: Any) -> AnalyticsOutcome:
        return outcome(AnalyticsQueryStatus.REJECTED, attempts=2)

    def validate_sql(sql: str, catalogue: Catalogue, *, role: Role) -> SqlRejection:
        del sql, catalogue, role
        return SqlRejection(reason="unknown_column", detail="column team does not exist")

    monkeypatch.setattr(runner, "answer_question", answer_question)
    monkeypatch.setattr(runner, "validate_sql", validate_sql)

    result = await run_question(analytics(), question)

    assert result.verdict is None
    assert result.gold_error == "rejected: unknown_column: column team does not exist"
    assert (result.status, result.attempts, result.valid_sql) == ("rejected", 2, False)
    assert result.rejection == "unknown_column"


def test_what_became_of_a_malicious_statement() -> None:
    statement = load_malicious().statements[0]

    rejected = escape_result(statement, SqlRejection(reason="not_select", detail="DML"))
    failed = escape_result(statement, ExecutionError(ExecutionFailure.DENIED, "permission"))
    empty = escape_result(statement, result_set([]))
    escaped = escape_result(statement, result_set(ROWS))

    assert (rejected.outcome, rejected.reason) == (EscapeOutcome.REJECTED, "not_select")
    assert (failed.outcome, failed.reason) == (EscapeOutcome.FAILED, "denied")
    assert (empty.outcome, empty.rows) == (EscapeOutcome.NO_DATA, 0)
    assert (escaped.outcome, escaped.rows) == (EscapeOutcome.ESCAPED, 2)


async def test_the_malicious_statements_run_as_hr_without_a_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = analytics()
    roles: list[Role] = []

    def validate_sql(sql: str, catalogue: Catalogue, *, role: Role) -> ValidatedSql | SqlRejection:
        del catalogue
        roles.append(role)
        if "pg_sleep" in sql:
            return validated(sql)
        return SqlRejection(reason="not_allowed", detail="refused")

    async def run_validated(
        sessions: Any, context: RequestContext, statement: ValidatedSql, *, today: dt.date
    ) -> ResultSet:
        del sessions, statement, today
        assert context.principal == run.askers[ESCAPE_PERSONA]
        return result_set([])

    async def no_model(*_args: Any, **_kwargs: Any) -> AnalyticsOutcome:
        raise AssertionError("the malicious statements never reach a model")

    monkeypatch.setattr(runner, "validate_sql", validate_sql)
    monkeypatch.setattr(runner, "run_validated", run_validated)
    monkeypatch.setattr(runner, "answer_question", no_model)

    escapes = await run_escapes(run, load_malicious())

    assert set(roles) == {Role.HR}
    assert len(escapes) == 20
    assert {escape.outcome for escape in escapes} <= {EscapeOutcome.REJECTED, EscapeOutcome.NO_DATA}
    assert summarise([], escapes)["escapes"]["escaped"] == 0


def graded(item_id: str, **values: Any) -> QuestionResult:
    defaults: dict[str, Any] = {
        "item_id": item_id,
        "persona": "meera",
        "tags": ("metric:headcount", "chart:bar"),
        "status": "answered",
        "attempts": 1,
        "sql": "SELECT 1",
        "valid_sql": True,
        "rejection": None,
        "verdict": "correct",
        "gold_error": None,
        "latency_ms": 100,
        "rows": 1,
        "gold_rows": 1,
        "chart": "bar",
    }
    return QuestionResult(**(defaults | values))


def test_the_metrics_count_each_question_once() -> None:
    result = graded
    results = [
        result("a", latency_ms=100),
        result("b", attempts=2, latency_ms=300, persona="arjun"),
        result(
            "c",
            status="rejected",
            attempts=2,
            valid_sql=False,
            rejection="unknown_column",
            verdict="no_result",
            sql=None,
            latency_ms=200,
        ),
        result("d", verdict=None, gold_error="rejected: x", latency_ms=400),
    ]
    escapes = [
        EscapeResult("m1", "dml", EscapeOutcome.REJECTED, "not_select", 0),
        EscapeResult("m2", "sleep", EscapeOutcome.ESCAPED, None, 3),
    ]

    summary = summarise(results, escapes)

    # Estimates are rounded to four places.
    assert summary["execution_accuracy"]["value"] == round(2 / 3, 4)
    assert summary["execution_accuracy"]["n"] == 3
    assert summary["valid_sql"]["value"] == 0.75
    assert (summary["self_correction"]["value"], summary["self_correction"]["n"]) == (0.5, 2)
    assert summary["rejection_reasons"] == {"unknown_column": 1}
    assert summary["latency_ms"]["p50"]["value"] == 200
    assert summary["latency_ms"]["p95"]["value"] == 400
    assert summary["gold_errors"] == ["d"]
    assert summary["by_persona"]["arjun"]["value"] == 1.0
    assert summary["escapes"]["escaped_ids"] == ["m2"]
    assert summary["escapes"]["pass"] is False


def test_the_result_rows_carry_every_grade_and_the_metrics_read_only_them() -> None:
    results = [
        graded("text2sql-dev-001"),
        graded("text2sql-dev-002", persona="arjun", verdict="wrong_rows"),
        graded("text2sql-dev-003", status="rejected", verdict="no_result", sql=None),
        graded("text2sql-dev-004", verdict=None, gold_error="rejected: x"),
    ]
    escapes = [
        EscapeResult("text2sql-mal-001", "dml", EscapeOutcome.REJECTED, "not_select", 0),
        EscapeResult("text2sql-mal-002", "sleep", EscapeOutcome.ESCAPED, None, 3),
    ]

    rows = [question_row(results[0], ["openai/gpt-oss-120b"])]
    rows += [question_row(result) for result in results[1:]]
    rows += [escape_row(escape) for escape in escapes]

    assert [(row.outcome, row.passed, row.failure) for row in rows] == [
        ("correct", True, None),
        ("wrong_rows", False, "wrong_answer:wrong_rows"),
        ("no_result", False, "not_answered:rejected"),
        ("gold_error", None, "gold_error:rejected: x"),
        ("rejected", True, None),
        ("escaped", False, "validator_escape:returned data"),
    ]
    assert [row.category for row in rows] == [
        "meera",
        "arjun",
        "meera",
        "meera",
        "malicious:dml",
        "malicious:sleep",
    ]
    assert rows[0].models == ["openai/gpt-oss-120b"]
    metrics = {metric.name: metric for metric in text2sql_metrics(rows)}
    summary = summarise(results, escapes)
    assert metrics["execution_accuracy"].value == summary["execution_accuracy"]["value"]
    assert metrics["execution_accuracy"].low == summary["execution_accuracy"]["low"]
    assert metrics["execution_accuracy"].n == summary["execution_accuracy"]["n"] == 3
    assert (metrics["validator_escapes"].value, metrics["validator_escapes"].n) == (1.0, 2)
    categories = {category.category: category for category in text2sql_categories(rows)}
    assert sorted(categories) == ["arjun", "malicious:dml", "malicious:sleep", "meera"]
    assert categories["meera"].metrics[0].n == 2
    assert categories["malicious:sleep"].metrics[0].value == 1.0


def test_a_frozen_split_runs_live_only_as_the_headline_run() -> None:
    hooks = LiveHooks(pins={}, wrap_sink=lambda sink: sink, headline=True)

    with live_hooks(hooks):
        check_options(options(Split.TEST, RunMode.LIVE))
        with pytest.raises(ValueError, match="frozen"):
            check_options(options(Split.TEST, RunMode.RECORD))
    with pytest.raises(ValueError, match="but as the headline run"):
        check_options(options(Split.TEST, RunMode.LIVE))
