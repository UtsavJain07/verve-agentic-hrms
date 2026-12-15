"""Budgets on model calls: what one run, one person and everyone may spend.

- `RunBudget`: one run, such as answering a question, may make `max_calls` chat calls (repairs
  included) of `max_tokens` tokens in all (2 and 6,000 for an ask); embedding and reranking do
  not count.
- `DailyBudgets`: a person's chat tokens in a UTC day (`AI_DAILY_BUDGET_USER_TOKENS`), and
  everyone's interactive chat tokens (`AI_DAILY_BUDGET_GLOBAL_TOKENS`, when set), read from the
  usage ledger, replayed calls included so a replay spends as its recording did.

Each is checked before a call with the call's estimate; one that would be passed raises
`BudgetExceeded`, with the seconds until the next UTC midnight for the daily ones.
"""

import uuid
from datetime import date
from typing import TYPE_CHECKING, Final

from verve.ai.llm.errors import BudgetExceeded, BudgetScope

if TYPE_CHECKING:
    from verve.ai.llm.ledger import UsageSink

ASK_MAX_CALLS: Final = 2
ASK_MAX_TOKENS: Final = 6000


class RunBudget:
    """What one run, such as answering a question, may spend on chat calls, repairs included.

    Embedding and reranking do not count. One budget is shared by every request of its run, so
    its counters say what the run has spent so far.

    Args:
        max_calls: The most chat calls.
        max_tokens: The most tokens, in and out, of all those calls together.

    Raises:
        ValueError: If either limit is below one.
    """

    def __init__(self, *, max_calls: int = ASK_MAX_CALLS, max_tokens: int = ASK_MAX_TOKENS) -> None:
        if max_calls < 1 or max_tokens < 1:
            raise ValueError("A run budget allows at least one call and one token.")
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.calls = 0
        self.tokens = 0

    def __repr__(self) -> str:
        spent = f"calls={self.calls}/{self.max_calls}, tokens={self.tokens}/{self.max_tokens}"
        return f"RunBudget({spent})"

    def check(self, estimate: int) -> None:
        """Refuse a call that would pass the budget.

        Args:
            estimate: The call's expected tokens.

        Raises:
            BudgetExceeded: If one more call, or its tokens, would pass the budget.
        """
        if self.calls + 1 > self.max_calls or self.tokens + estimate > self.max_tokens:
            raise BudgetExceeded(BudgetScope.RUN)

    def spend(self, tokens: int) -> None:
        """Count one call and the tokens it used."""
        self.calls += 1
        self.tokens += tokens

    def narrow(self, max_calls: int, max_tokens: int) -> None:
        """Lower the limits, keeping what was spent: a run narrows to its route once routed.

        A limit is never raised: narrowing to more than the current limit keeps it.

        Args:
            max_calls: The most chat calls, those made already included.
            max_tokens: The most tokens, those used already included.

        Raises:
            ValueError: If either limit is below one.
        """
        if max_calls < 1 or max_tokens < 1:
            raise ValueError("A run budget allows at least one call and one token.")
        self.max_calls = min(self.max_calls, max_calls)
        self.max_tokens = min(self.max_tokens, max_tokens)

    @property
    def exhausted(self) -> bool:
        """Whether no further call fits: every call or every token is spent."""
        return self.calls >= self.max_calls or self.tokens >= self.max_tokens


class DailyBudgets:
    """A person's and everyone's chat tokens of a UTC day, from the usage ledger.

    Args:
        sink: The ledger the day's calls are read from.
        user_tokens: A person's tokens a day; `None` for no such budget.
        global_tokens: Everyone's interactive tokens a day; `None` for no such budget.
    """

    def __init__(
        self, sink: "UsageSink", *, user_tokens: int | None, global_tokens: int | None
    ) -> None:
        self._sink = sink
        self._user_tokens = user_tokens
        self._global_tokens = global_tokens

    async def check(
        self,
        estimate: int,
        *,
        user_id: uuid.UUID | None,
        interactive: bool,
        day: date,
        day_left: float,
    ) -> None:
        """Refuse a call that would pass a daily budget.

        Args:
            estimate: The call's expected tokens.
            user_id: Who the call is for; the per-person budget applies only with one.
            interactive: Whether the call is interactive; the global budget counts only those.
            day: The UTC day.
            day_left: The seconds until the next UTC midnight.

        Raises:
            BudgetExceeded: If the call would pass the person's or the global budget.
        """
        if self._user_tokens is not None and user_id is not None:
            used = await self._sink.chat_tokens(day, user_id=user_id)
            if used + estimate > self._user_tokens:
                raise BudgetExceeded(BudgetScope.USER, retry_after=day_left)
        if self._global_tokens is not None and interactive:
            used = await self._sink.chat_tokens(day, interactive_only=True)
            if used + estimate > self._global_tokens:
                raise BudgetExceeded(BudgetScope.GLOBAL, retry_after=day_left)
