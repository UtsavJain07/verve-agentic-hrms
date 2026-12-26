"""Request and response bodies of Ask your data."""

import datetime as dt
import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from verve.ai.analytics.answer import MAX_QUESTION
from verve.ai.analytics.catalogue import CatalogueColumn
from verve.ai.analytics.charts import ChartSpec, ChartType, ResultCell, ResultColumn
from verve.ai.analytics.dashboards import DashboardName
from verve.ai.analytics.models import AnalyticsQueryFlag, AnalyticsQueryStatus
from verve.core.schemas import Instant

QuestionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION)
]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Requests


class AnalyticsQuestion(_Body):
    """A question about the company's people data.

    Attributes:
        question: The question, 1-500 characters.
    """

    question: QuestionText


class AnalyticsPinCreate(_Body):
    """An answer to pin to the Command Center.

    Attributes:
        query_id: The answered question, one of yours.
    """

    query_id: uuid.UUID


# Responses


class AnalyticsCatalogueView(BaseModel):
    """A view you may ask about.

    Attributes:
        name: The view's name.
        description: What it holds.
        grain: What one row is.
        columns: Its columns, with their units.
        example_questions: Questions it answers.
    """

    name: str
    description: str
    grain: str
    columns: list[CatalogueColumn]
    example_questions: list[str]


class AnalyticsCatalogue(BaseModel):
    """What you may ask about: the views your role may use.

    Attributes:
        views: The views.
    """

    views: list[AnalyticsCatalogueView]


class AnalyticsResult(BaseModel):
    """The rows an answer's statement returned.

    Attributes:
        columns: The columns, with their kinds.
        rows: The rows.
        row_count: How many rows.
    """

    columns: list[ResultColumn]
    rows: list[list[ResultCell]]
    row_count: int


class DashboardTile(BaseModel):
    """A prebuilt dashboard's chart and data.

    Attributes:
        name: The dashboard.
        title: Its title.
        sql: The statement that ran.
        chart: How it is drawn.
        result: Its rows, when it ran.
        problem: Why there are no rows, when it did not.
    """

    name: DashboardName
    title: str
    sql: str
    chart: ChartSpec
    result: AnalyticsResult | None
    problem: str | None


class AnalyticsDashboards(BaseModel):
    """The prebuilt dashboards you may see.

    Attributes:
        as_of: The business date the data runs to.
        tiles: The dashboards.
    """

    as_of: dt.date
    tiles: list[DashboardTile]


class AnalyticsAnswer(BaseModel):
    """A question's answer, or why there is none.

    Attributes:
        id: The question's entry in your history.
        question: The question.
        status: How it ended.
        sql: The statement that ran, or the last one tried.
        explanation: What the statement does, in plain words.
        chart: How the answer is drawn.
        columns: The result's columns.
        rows: The result's rows, at most 1,000.
        row_count: How many rows.
        attempts: How many statements were drafted, one or two.
        flags: What is worth knowing about the answer.
    """

    id: uuid.UUID
    question: str
    status: AnalyticsQueryStatus
    sql: str | None
    explanation: str | None
    chart: ChartSpec | None
    columns: list[ResultColumn]
    rows: list[list[ResultCell]]
    row_count: int
    attempts: int
    flags: list[AnalyticsQueryFlag]


class AnalyticsQuestionSummary(BaseModel):
    """A question in your history.

    Attributes:
        id: Its id.
        question: The question.
        status: How it ended.
        chart_type: How its answer was drawn, when there was one.
        row_count: How many rows it returned, when it ran.
        asked_at: When you asked.
    """

    id: uuid.UUID
    question: str
    status: AnalyticsQueryStatus
    chart_type: ChartType | None
    row_count: int | None
    asked_at: Instant


class AnalyticsPin(BaseModel):
    """A pinned answer, run again for you.

    Attributes:
        id: The pin's id.
        question: The question it answers.
        title: Its title.
        sql: Its statement.
        chart: How it is drawn.
        query_id: The question it was pinned from.
        created_at: When it was pinned.
        result: Its rows today, when it still runs for you.
        problem: Why it has no rows, such as "no longer available".
    """

    id: uuid.UUID
    question: str
    title: str
    sql: str
    chart: ChartSpec
    query_id: uuid.UUID | None
    created_at: Instant
    result: AnalyticsResult | None
    problem: str | None
