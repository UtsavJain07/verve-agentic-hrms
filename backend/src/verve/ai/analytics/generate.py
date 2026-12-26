"""Drafting the SQL for a question, on the strong tier.

`generate_sql` sends the catalogue (the views the asker's role may use), the calendar (today, the
last complete quarters, the financial years and the last twelve months) and the question to the
`analytics.sql` prompt, and reads the answer as `SqlDraft`: one statement, a proposed chart and
a short explanation. A second attempt carries `feedback`: the rejected statement and why.

The question and the feedback are escaped before they go into their tags, so neither can close
its tag; the prompt tells the model both are data. Output is capped at 500 tokens, at
temperature 0, on the strong tier.
"""

import html
import uuid
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from verve.ai.analytics.charts import ChartDraft
from verve.ai.analytics.validate import MAX_SQL_CHARACTERS
from verve.ai.llm import Gateway
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.types import BudgetClass, LLMRequest, PromptRef, Purpose, Tier
from verve.core.config import RecordSource

SQL_PROMPT: Final = "analytics.sql"
SQL_PROMPT_VERSION: Final = 1
SQL_MAX_OUTPUT_TOKENS: Final = 500
MAX_EXPLANATION: Final = 600
NO_ANSWER: Final = "I can't answer that from the analytics views."


class SqlDraft(BaseModel):
    """The model's answer to a question.

    Attributes:
        sql: One SQL statement over the analytics views; empty when none answers the question.
        chart: The chart it proposes.
        explanation: What the statement does, in plain words.
    """

    model_config = ConfigDict(extra="forbid")

    sql: str = Field(max_length=MAX_SQL_CHARACTERS)
    chart: ChartDraft
    explanation: str = Field(max_length=MAX_EXPLANATION)


@dataclass(frozen=True, slots=True)
class SqlOutcome:
    """A drafted statement, and which model drafted it.

    Attributes:
        draft: The model's answer.
        model: The model that answered.
        source: Who answered when the call was recorded or replayed.
        repaired: Whether the answer needed the structured output's repair.
        request_sha256: The digest of the request answered, its recording's key.
    """

    draft: SqlDraft
    model: str
    source: RecordSource | None
    repaired: bool
    request_sha256: str | None = None


async def generate_sql(  # noqa: PLR0913 - keyword-only, one per input of the prompt and the call
    gateway: Gateway,
    question: str,
    *,
    catalogue_text: str,
    calendar: str,
    feedback: str | None = None,
    run_id: uuid.UUID | None = None,
    run_budget: RunBudget | None = None,
    budget_class: BudgetClass,
    user_id: uuid.UUID | None = None,
) -> SqlOutcome:
    """Draft the SQL for one question.

    Args:
        gateway: The model gateway.
        question: The asker's question.
        catalogue_text: The catalogue, rendered for the asker's role.
        calendar: The calendar block for today.
        feedback: The previous attempt's statement and why it failed, on the retry.
        run_id: The Vera run asking, when one is.
        run_budget: That run's budget, which the call counts against.
        budget_class: Whose share of the daily limits the call uses.
        user_id: The asker's user id, for the call ledger.

    Returns:
        The draft and which model wrote it.

    Raises:
        StructuredOutputError: If the answer is no draft, even after the repair.
        QuotaExhausted, BudgetExceeded, ProviderUnavailable: As the gateway raises them.
    """
    request = LLMRequest(
        purpose=Purpose.SQL,
        tier=Tier.STRONG,
        prompt=PromptRef(
            id=SQL_PROMPT,
            version=SQL_PROMPT_VERSION,
            variables={
                "catalogue": catalogue_text,
                "calendar": calendar,
                "question": _escaped(question),
                "feedback": _escaped(feedback or ""),
            },
        ),
        temperature=0.0,
        max_output_tokens=SQL_MAX_OUTPUT_TOKENS,
        budget_class=budget_class,
        run_id=run_id,
        user_id=user_id,
        run_budget=run_budget,
    )
    answer = await gateway.structured(request, SqlDraft)
    return SqlOutcome(
        draft=answer.value,
        model=answer.response.model,
        source=answer.response.source,
        repaired=answer.repaired,
        request_sha256=answer.response.request_sha256,
    )


def feedback_for(sql: str, problem: str) -> str:
    """Return the feedback of a retry: the refused statement and why it was refused."""
    return f"Your statement:\n{sql.strip() or '(empty)'}\nIt was refused because: {problem.strip()}"


def _escaped(text: str) -> str:
    return html.escape(text, quote=False)
