"""The knowledge tool: the policy passages that best answer a question.

It retrieves, and never answers: the passages come back with their ids, so the answer can cite
them, and with their text marked as data, since a policy's text is not an instruction.
"""

import uuid
from typing import Final

from pydantic import Field

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.llm.types import BudgetClass, CallContext, Purpose
from verve.ai.rag.retrieval import Candidate, retrieve
from verve.ai.tools.base import (
    Effect,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.registry import tool

MAX_PASSAGES: Final = 3


class SearchArgs(ToolArgs):
    """The arguments of `search_policies`."""

    query: str = Field(
        min_length=3,
        max_length=300,
        description="The question, standing on its own, as a person would ask it.",
    )


class PassageLine(ToolValue):
    """One passage of a policy in effect.

    Attributes:
        chunk_id: The passage, for citing it.
        version_id: Its document version.
        document_id: Its document.
        title: The policy's title.
        header: Where the passage sits in the policy.
        text: Its text, marked as data.
    """

    chunk_id: uuid.UUID
    version_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    header: str
    text: str

    def line(self) -> str:
        """Return the passage on one line, without its ids."""
        # The contextual header already starts with the policy's title.
        return f"{self.header or self.title}: {self.text}"


def passage_line(candidate: Candidate) -> PassageLine:
    """Return a retrieved passage as a line, its text marked as data."""
    return PassageLine(
        chunk_id=candidate.chunk_id,
        version_id=candidate.version_id,
        document_id=candidate.document_id,
        title=candidate.title,
        header=candidate.header,
        text=mark_untrusted(candidate.content, DataKind.PASSAGE),
    )


class Passages(ToolOutput):
    """The passages that best answer a question, best first.

    Attributes:
        passages: At most three passages.
        degraded: What did not work as usual (the vector search, the reranker), if anything.
    """

    passages: list[PassageLine]
    degraded: list[str]

    def fact_lines(self) -> list[str]:
        """One line per passage."""
        if not self.passages:
            return ["No policy passage answers that."]
        return [passage.line() for passage in self.passages]


@tool(
    name="search_policies",
    specialist=Specialist.KNOWLEDGE,
    permission=None,
    effect=Effect.READ,
    scope=Scope.KNOWLEDGE_READ,
)
async def search_policies(ctx: ToolContext, args: SearchArgs) -> Passages:
    """Find the company policy passages that best answer a question, with their ids to cite."""
    found = await retrieve(
        ctx.sessions,
        ctx.context,
        args.query,
        gateway=ctx.gateway,
        today=ctx.today,
        call=CallContext(
            purpose=Purpose.RETRIEVE,
            budget_class=BudgetClass.INTERACTIVE,
            user_id=ctx.principal.user_id,
            run_id=ctx.run_id,
        ),
    )
    return Passages(
        passages=[passage_line(source) for source in found.sources[:MAX_PASSAGES]],
        degraded=[problem.value for problem in found.degraded],
    )
