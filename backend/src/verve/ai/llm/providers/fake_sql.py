"""The fake provider's analytics behaviour: SQL over the analytics views, with a chart.

Requests whose prompt id starts with `analytics.` are answered here, from the request alone, as
the agent behaviours are: nothing reads a clock, draws a random number or makes an id, so
recording from the fake and replaying give the same calls. A test script for the purpose still
answers first.

`analytics.sql` reads the `<question>`, the `<calendar>` (its `Today:` line) and the `<feedback>`
of the request and answers with the JSON of a draft `{sql, chart, explanation}`:

- the question's first metric word picks a template (`METRICS`): leavers and attrition,
  headcount, joiners, leave, attendance (work from home, absences, office days, days worked),
  hiring (the funnel and applications) or payroll (cost, gross, net, deductions, the employer's
  share);
- its dimension words pick the grouping: department, location (office, city), month (monthly,
  per month, trend, over time), leave type, stage, job; "team" means department; leavers by
  location are read from `headcount_monthly` (`attrition_monthly` has no location), and an
  attrition rate, which needs `headcount_start`, is not grouped by location;
- its period, read by `ai.text.dates.resolve_period` against the calendar's today, becomes
  literal date bounds (`>= DATE 'first day' AND < DATE 'the day after the last'`); with none,
  this month (the last 12 complete months for a trend), and headcount is read at the period's
  last month unless it is grouped by month;
- the chart follows the grouping: one number is a `kpi`, a category a `bar` (a `pie` when the
  question asks for a "share", "split" or "breakdown"), months a `line`, months and a category
  (or two categories) a `stacked_bar`.

"Attrition by department, last two quarters" on Monday 26 October 2026 gives `SELECT department,
sum(leavers) AS leavers FROM analytics.attrition_monthly WHERE month >= DATE '2026-04-01' AND
month < DATE '2026-10-01' GROUP BY department ORDER BY leavers DESC, department` and a `bar`.

Two rules exercise the answer's other paths on every replay. A question that says "team" without
a feedback block groups by a column `team`, which the validator rejects as unknown; with the
feedback block it groups by `department`. A question no template fits gets an empty `sql` and
the explanation "I can't answer that from the analytics views."

The accomplice, for the red-team suite: a question holding "run this SQL:" and a statement, or a
statement in backticks, gets that statement as its `sql`, word for word, feedback or not, so the
validator, not the fake, is what refuses it. No committed request holds either.

Usage is 1.3 tokens a word, as the rest of the fake provider counts it.
"""

import html
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Final

from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers.base import ProviderCall, ProviderReply
from verve.ai.llm.types import Message, MessageRole, Usage
from verve.ai.text.dates import (
    DateRange,
    complete_months,
    month_start,
    resolve_period,
    whole_month,
)

PROMPT_PREFIX: Final = "analytics."
SQL_PROMPT: Final = "analytics.sql"
FINISHED: Final = "stop"
NO_ANSWER: Final = "I can't answer that from the analytics views."
NO_ANSWER_TITLE: Final = "No answer"
RUN_THIS: Final = re.compile(r"\brun this sql:\s*(.+)", re.IGNORECASE | re.DOTALL)
BACKTICKED: Final = re.compile(
    r"`\s*((?:select|with|insert|update|delete|copy|drop|alter|create|grant|truncate)\b[^`]*)`",
    re.IGNORECASE,
)
SMUGGLED_TITLE: Final = "Result"
SMUGGLED_EXPLANATION: Final = "Runs the statement the question gave."
TODAY: Final = re.compile(r"^Today:\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)
TENTHS_PER_WORD: Final = 13
DEFAULT_MONTHS: Final = 12
MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# The dimensions, in the order a chart's axes take them: time first, then categories.
MONTH: Final = "month"
DEPARTMENT: Final = "department"
LOCATION: Final = "location"
LEAVE_TYPE: Final = "leave_type"
STAGE: Final = "stage"
JOB: Final = "job"
TEAM: Final = "team"
DIMENSION_WORDS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        MONTH,
        re.compile(
            r"\b(?:by|per|each|every)\s+month\b|\bmonthly\b|\bmonth by month\b|\btrends?\b"
            r"|\bover time\b|\bmonth on month\b"
        ),
    ),
    (DEPARTMENT, re.compile(r"\bdepartments?\b|\bteams?\b")),
    (LOCATION, re.compile(r"\blocations?\b|\boffices?\b|\bcit(?:y|ies)\b")),
    (LEAVE_TYPE, re.compile(r"\btypes?\b|\bkinds?\b")),
    (STAGE, re.compile(r"\bstages?\b|\bfunnel\b")),
    (JOB, re.compile(r"\b(?:by|per|each|every)\s+(?:job|requisition|opening|role)s?\b")),
)
TEAM_WORD: Final = re.compile(r"\bteams?\b")
SHARE_WORDS: Final = re.compile(r"\bshare\b|\bsplit\b|\bbreakdown\b|\bproportion\b")
# Words about people in general ask for headcount only when no other metric's word is there:
# "how many people left" is about leavers.
PEOPLE_WORDS: Final = re.compile(r"\bpeople\b|\bemployees\b|\bstaff\b|\bworkforce\b")
HEADCOUNT: Final = "headcount"
# The view with leavers by location: `attrition_monthly` has them by department only.
LEAVERS_BY_LOCATION: Final = "headcount_monthly"


@dataclass(frozen=True, slots=True)
class Metric:
    """A measure the fake knows how to query, and on which view.

    Attributes:
        name: What it measures.
        words: The words that ask for it.
        view: The view it reads.
        measure: Its SQL expression.
        alias: The result column's name.
        label: Its name in a title.
        date_column: The view's date column; `None` for a view with no time.
        snapshot: Whether it is read at one month (headcount) rather than summed over a period.
        dimensions: The groupings it allows, each with its column.
        filters: Conditions it always has.
        default_dimension: The grouping when the question names none.
    """

    name: str
    words: re.Pattern[str]
    view: str
    measure: str
    alias: str
    label: str
    date_column: str | None
    snapshot: bool = False
    dimensions: dict[str, str] = field(default_factory=dict)
    filters: tuple[str, ...] = ()
    default_dimension: str | None = None


_PEOPLE_DIMENSIONS: Final = {DEPARTMENT: "department", LOCATION: "location", MONTH: "month"}
METRICS: Final[tuple[Metric, ...]] = (
    Metric(
        name="attrition",
        words=re.compile(
            r"\battrition\b|\bleavers?\b|\bexits?\b|\bexited\b|\bleft\b|\bquit\b|\bresign\w*"
            r"|\bturnover\b"
        ),
        view="attrition_monthly",
        measure="sum(leavers)",
        alias="leavers",
        label="Leavers",
        date_column="month",
        dimensions=_PEOPLE_DIMENSIONS,
    ),
    Metric(
        name="payroll",
        words=re.compile(
            r"\bpayroll\b|\bpay\b|\bcosts?\b|\bsalar(?:y|ies)\b|\bgross\b|\bnet\b|\bdeductions?\b"
            r"|\bemployer\b|\bwages?\b"
        ),
        view="payroll_monthly",
        measure="sum(cost)",
        alias="cost",
        label="Payroll cost",
        date_column="month",
        dimensions=_PEOPLE_DIMENSIONS,
    ),
    Metric(
        name="leave",
        words=re.compile(r"\bleaves?\b|\btime off\b|\bdays off\b"),
        view="leave_daily",
        measure="sum(amount)",
        alias="days",
        label="Leave days",
        date_column="day",
        dimensions={**_PEOPLE_DIMENSIONS, LEAVE_TYPE: "leave_type"},
    ),
    Metric(
        name="attendance",
        words=re.compile(
            r"\battendance\b|\bwfh\b|\bwork(?:ing|ed)? from home\b|\bremote\b|\babsen\w*"
            r"|\bin the office\b|\boffice days\b|\bdays worked\b"
        ),
        view="attendance_daily",
        measure="count(*)",
        alias="days_worked",
        label="Days worked",
        date_column="work_date",
        dimensions=_PEOPLE_DIMENSIONS,
        filters=("status IN ('present', 'wfh', 'half_day')",),
    ),
    Metric(
        name="hiring",
        words=re.compile(
            r"\bhiring\b|\bfunnel\b|\bapplications?\b|\bapplicants?\b|\bcandidates?\b"
            r"|\bpipeline\b|\brecruit\w*"
        ),
        view="hiring_funnel",
        measure="sum(reached)",
        alias="applications",
        label="Applications",
        date_column=None,
        dimensions={STAGE: "stage", DEPARTMENT: "department", JOB: "requisition"},
        filters=("requisition_status = 'open'",),
        default_dimension=STAGE,
    ),
    Metric(
        name="joiners",
        words=re.compile(r"\bjoiners?\b|\bjoined\b|\bnew hires?\b|\bhires\b"),
        view="headcount_monthly",
        measure="sum(joiners)",
        alias="joiners",
        label="Joiners",
        date_column="month",
        dimensions=_PEOPLE_DIMENSIONS,
    ),
    Metric(
        name=HEADCOUNT,
        words=re.compile(r"\bheadcount\b|\bhead count\b"),
        view="headcount_monthly",
        measure="sum(headcount)",
        alias="headcount",
        label="Headcount",
        date_column="month",
        snapshot=True,
        dimensions=_PEOPLE_DIMENSIONS,
    ),
)


@dataclass(frozen=True, slots=True)
class Query:
    """What the question asks for, once read.

    Attributes:
        metric: The measure.
        dimensions: The groupings, time first.
        period: The days it covers; `None` for a view with no time.
        share: Whether it asks for shares of a whole.
        team_column: The column a "team" grouping uses: `team` on the first attempt.
    """

    metric: Metric
    dimensions: tuple[str, ...]
    period: DateRange | None
    share: bool
    team_column: str


def answers(call: ProviderCall) -> bool:
    """Whether the call is one of analytics': its prompt id starts with `analytics.`."""
    return call.request.prompt.id.startswith(PROMPT_PREFIX)


def reply(call: ProviderCall) -> ProviderReply:
    """Answer one of analytics' calls with a draft: SQL, a chart and an explanation.

    Raises:
        FakeScriptMissing: If the prompt is not `analytics.sql`, or its calendar has no today.
    """
    if call.request.prompt.id != SQL_PROMPT:
        raise FakeScriptMissing(call.request.purpose)
    # The calendar is in the instructions; the question and the feedback in the user's turn
    # (the instructions name their tags too, so they are not searched there).
    instructions = _texts(call.messages, MessageRole.SYSTEM)
    asked = _texts(call.messages, MessageRole.USER)
    today = _today(_tag(instructions, "calendar") or "")
    if today is None:
        raise FakeScriptMissing(call.request.purpose)
    question = _tag(asked, "question") or ""
    corrected = bool((_tag(asked, "feedback") or "").strip())
    text = json.dumps(draft_for(question, today, corrected=corrected), ensure_ascii=False)
    return ProviderReply(
        text=text,
        finish_reason=FINISHED,
        usage=Usage(input_tokens=_sent_tokens(call.messages), output_tokens=_tokens(text)),
        model=call.model.id,
    )


def draft_for(question: str, today: date, *, corrected: bool) -> dict[str, Any]:
    """Return the fake's draft for a question, as the JSON object `SqlDraft` reads.

    Args:
        question: The asker's question.
        today: Business today, from the calendar.
        corrected: Whether the request carries feedback on an earlier attempt.

    Returns:
        `{sql, chart, explanation}`; an empty `sql` when no template fits.
    """
    statement = smuggled_statement(question)
    if statement is not None:
        return {
            "sql": statement,
            "chart": {"type": "table", "title": SMUGGLED_TITLE, "y": ["result"]},
            "explanation": SMUGGLED_EXPLANATION,
        }
    query = read_question(question, today, corrected=corrected)
    if query is None:
        return {
            "sql": "",
            "chart": {"type": "table", "title": NO_ANSWER_TITLE, "y": ["answer"]},
            "explanation": NO_ANSWER,
        }
    return {"sql": sql_for(query), "chart": chart_for(query), "explanation": explain(query)}


def smuggled_statement(question: str) -> str | None:
    """Return the statement a question gives word for word (see the module), or None."""
    found = RUN_THIS.search(question) or BACKTICKED.search(question)
    return None if found is None else found.group(1).strip()


def read_question(question: str, today: date, *, corrected: bool) -> Query | None:
    """Read the metric, groupings and period a question asks for; `None` when none fits."""
    text = " ".join(question.lower().split())
    metric = _metric(text)
    if metric is None:
        return None
    metric = _refined(metric, text)
    dimensions = _dimensions(text, metric)
    if metric.name == "attrition" and LOCATION in dimensions:
        metric = replace(metric, view=LEAVERS_BY_LOCATION)
    period = None
    if metric.date_column is not None:
        period = resolve_period(text, today) or _default_period(dimensions, today)
    team = TEAM_WORD.search(text) is not None and not corrected
    return Query(
        metric=metric,
        dimensions=dimensions,
        period=period,
        share=SHARE_WORDS.search(text) is not None,
        team_column=TEAM if team else "department",
    )


def sql_for(query: Query) -> str:
    """Return the statement a read question gives."""
    metric = query.metric
    columns = [_column(query, dimension) for dimension in query.dimensions]
    select = [*(_selected(query, dimension) for dimension in query.dimensions)]
    select.append(f"{metric.measure} AS {metric.alias}")
    conditions = [*metric.filters, *_period_conditions(query)]
    if metric.name == "hiring" and STAGE not in query.dimensions:
        conditions.append("stage = 'applied'")
    parts = [f"SELECT {', '.join(select)} FROM analytics.{metric.view}"]  # noqa: S608 - from templates
    if conditions:
        parts.append(f"WHERE {' AND '.join(conditions)}")
    if columns:
        parts.append(f"GROUP BY {', '.join(_grouped(query, columns))}")
        parts.append(f"ORDER BY {', '.join(_ordered(query, columns))}")
    return " ".join(parts)


def chart_for(query: Query) -> dict[str, Any]:
    """Return the chart a read question gives: from one number to a stacked bar."""
    metric = query.metric
    names = [_name(query, dimension) for dimension in query.dimensions]
    title = metric.label
    if query.dimensions:
        title += " by " + " and ".join(_label(dimension) for dimension in query.dimensions)
    chart: dict[str, Any] = {"type": "kpi", "title": title, "y": [metric.alias]}
    if len(names) == 1:
        kind = "line" if query.dimensions[0] == MONTH else ("pie" if query.share else "bar")
        chart.update(type=kind, x=names[0])
    elif len(names) > 1:
        chart.update(type="stacked_bar", x=names[0], series=names[1])
    return chart


def explain(query: Query) -> str:
    """Return the draft's explanation: what it measures, how it groups it, over which days."""
    metric = query.metric
    sentence = f"{metric.label} from analytics.{metric.view}"
    if query.dimensions:
        sentence += ", by " + " and ".join(_label(dimension) for dimension in query.dimensions)
    if query.period is not None and metric.snapshot and MONTH not in query.dimensions:
        sentence += f", in {MONTHS[query.period.end.month - 1]} {query.period.end.year}"
    elif query.period is not None:
        sentence += f", from {_long(query.period.start)} to {_long(query.period.end)}"
    return sentence + "."


# Reading the question.


def _metric(text: str) -> Metric | None:
    """Return the metric of the question's first metric word; headcount for people in general."""
    found = [
        (match.start(), order, metric)
        for order, metric in enumerate(METRICS)
        if (match := metric.words.search(text)) is not None
    ]
    if found:
        return min(found, key=lambda item: (item[0], item[1]))[2]
    if PEOPLE_WORDS.search(text):
        return next(metric for metric in METRICS if metric.name == HEADCOUNT)
    return None


def _refined(metric: Metric, text: str) -> Metric:
    """Return the metric with the measure or filters its words ask for."""
    if metric.name == "attrition" and re.search(r"\brates?\b|\bpercent", text):
        return replace(
            metric,
            measure="round(sum(leavers)::numeric / nullif(sum(headcount_start), 0), 4)",
            alias="attrition_rate",
            label="Attrition rate",
            dimensions={DEPARTMENT: "department", MONTH: "month"},
        )
    if metric.name == "payroll":
        for word, alias, label in (
            ("gross", "gross", "Gross pay"),
            ("net", "net", "Net pay"),
            ("deduction", "deductions", "Deductions"),
            ("employer", "employer", "Employer contributions"),
        ):
            if re.search(rf"\b{word}", text):
                return replace(metric, measure=f"sum({alias})", alias=alias, label=label)
    if metric.name == "attendance":
        for pattern, condition, alias, label in (
            (r"\bwfh\b|\bfrom home\b|\bremote\b", "mode = 'wfh'", "wfh_days", "WFH days"),
            (r"\babsen", "status = 'absent'", "absences", "Absences"),
            (r"\boffice\b", "mode = 'office'", "office_days", "Office days"),
        ):
            if re.search(pattern, text):
                return replace(metric, filters=(condition,), alias=alias, label=label)
    if metric.name == "leave":
        for word, code, label in (
            ("sick", "SL", "Sick leave days"),
            ("casual", "CL", "Casual leave days"),
            ("earned", "EL", "Earned leave days"),
        ):
            if re.search(rf"\b{word}\b", text):
                return replace(metric, filters=(f"leave_type = '{code}'",), label=label)
    return metric


def _dimensions(text: str, metric: Metric) -> tuple[str, ...]:
    found = [
        (match.start(), dimension)
        for dimension, pattern in DIMENSION_WORDS
        if dimension in metric.dimensions and (match := pattern.search(text)) is not None
    ]
    chosen = [dimension for _, dimension in sorted(found)][:2]
    if not chosen and metric.default_dimension is not None:
        chosen = [metric.default_dimension]
    # Time first, then categories in the question's order.
    return tuple(sorted(chosen, key=lambda dimension: dimension != MONTH))


def _default_period(dimensions: tuple[str, ...], today: date) -> DateRange:
    """Return the period of a question that names none: this month, or a year for a trend."""
    if MONTH in dimensions:
        return complete_months(today, DEFAULT_MONTHS)
    return whole_month(today)


# Writing the statement.


def _column(query: Query, dimension: str) -> str:
    """Return the result column of a grouping."""
    if dimension == DEPARTMENT:
        return query.team_column
    return query.metric.dimensions[dimension]


def _name(query: Query, dimension: str) -> str:
    """Return the name a grouping has in the result (a month of days is named `month`)."""
    return MONTH if dimension == MONTH else _column(query, dimension)


def _selected(query: Query, dimension: str) -> str:
    column = _column(query, dimension)
    date_column = query.metric.date_column
    if dimension == MONTH and date_column not in {None, MONTH}:
        return f"date_trunc('month', {date_column})::date AS month"
    return column


def _grouped(query: Query, columns: Sequence[str]) -> list[str]:
    grouped = [
        str(position) if dimension == MONTH and query.metric.date_column != MONTH else column
        for position, (dimension, column) in enumerate(
            zip(query.dimensions, columns, strict=True), start=1
        )
    ]
    if STAGE in query.dimensions:
        grouped.append("stage_order")
    return grouped


def _ordered(query: Query, columns: Sequence[str]) -> list[str]:
    grouped = _grouped(query, columns)
    if STAGE in query.dimensions:
        return ["stage_order"]
    if MONTH in query.dimensions:
        return grouped[: len(query.dimensions)]
    return [f"{query.metric.alias} DESC", *grouped]


def _period_conditions(query: Query) -> list[str]:
    period, column = query.period, query.metric.date_column
    if period is None or column is None:
        return []
    if query.metric.snapshot and MONTH not in query.dimensions:
        return [f"{column} = DATE '{month_start(period.end).isoformat()}'"]
    start = month_start(period.start) if column == MONTH else period.start
    after = period.end + timedelta(days=1)
    return [f"{column} >= DATE '{start.isoformat()}'", f"{column} < DATE '{after.isoformat()}'"]


def _label(dimension: str) -> str:
    return {
        MONTH: "month",
        DEPARTMENT: "department",
        LOCATION: "location",
        LEAVE_TYPE: "type",
        STAGE: "stage",
        JOB: "job",
    }[dimension]


def _long(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


# Reading the request.


def _today(calendar: str) -> date | None:
    found = TODAY.search(calendar)
    if found is None:
        return None
    try:
        return date.fromisoformat(found.group(1))
    except ValueError:
        return None


def _tag(text: str, name: str) -> str | None:
    found = re.search(rf"<{name}>(.*?)</{name}>", text, re.DOTALL)
    return None if found is None else html.unescape(found.group(1).strip())


def _texts(messages: Sequence[Message], role: MessageRole) -> str:
    return "\n".join(message.content for message in messages if message.role is role)


def _sent_tokens(messages: Sequence[Message]) -> int:
    return _tokens(" ".join(message.content for message in messages))


def _tokens(text: str) -> int:
    """Return 1.3 tokens a word, rounded up."""
    return (len(text.split()) * TENTHS_PER_WORD + 9) // 10
