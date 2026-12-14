"""The AI gateway in tests: always the fake provider, never a network connection.

`ManualTicker` is real time made virtual: a sleep on it returns at once in wall time while the
ticker moves forward, so a test of quotas, retries and breakers runs a minute of waiting in
milliseconds and gives the same order of events every run. `prompt` writes a prompt file in
memory, and `prompts_with` adds such prompts to the package's own, for tests that call the
gateway with prompts of their own.
"""

import asyncio
import heapq
import itertools
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Final

from verve.ai.llm import Gateway
from verve.ai.llm.prompts import PromptRegistry, PromptTemplate, parse_prompt

TICKER_START: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
# Loop iterations the ticker lets ready tasks run before it jumps to the next sleeper's time:
# enough for a woken task to reach its next sleep through a few awaits.
SETTLE_ROUNDS: Final = 32


class ManualTicker:
    """A ticker whose time moves only when a test or a sleeper moves it.

    With `autojump` (the default), when every task is asleep on the ticker it jumps to the
    earliest sleeper's wake-up time and wakes it, as if that much real time had passed. Without
    it, time moves only through `advance`.

    Args:
        start: The UTC instant the ticker starts at; `utc_day` and `now` count from it.
        autojump: Whether sleeping moves time forward by itself.
    """

    def __init__(self, start: datetime = TICKER_START, *, autojump: bool = True) -> None:
        self._start = start.astimezone(UTC)
        self._elapsed = 0.0
        self._autojump = autojump
        self._sleepers: list[tuple[float, int, asyncio.Future[None]]] = []
        self._order = itertools.count()
        self._jump_pending = False

    def monotonic(self) -> float:
        """Return the seconds since the ticker started."""
        return self._elapsed

    def utc_day(self) -> date:
        """Return the ticker's UTC day."""
        return self.now().date()

    def now(self) -> datetime:
        """Return the ticker's instant, in UTC."""
        return self._start + timedelta(seconds=self._elapsed)

    def advance(self, seconds: float) -> None:
        """Move time forward by `seconds` and wake every sleeper due by then."""
        self._elapsed += max(seconds, 0.0)
        self._wake_due()

    async def sleep(self, seconds: float) -> None:
        """Wait `seconds` of the ticker's time; yield once for zero or less."""
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(self._sleepers, (self._elapsed + seconds, next(self._order), future))
        self._schedule_jump()
        await future

    def _schedule_jump(self) -> None:
        if self._autojump and not self._jump_pending:
            self._jump_pending = True
            asyncio.get_running_loop().call_soon(self._settle, SETTLE_ROUNDS)

    def _settle(self, rounds: int) -> None:
        # Each round is one turn of the event loop, so tasks that are ready run before time moves.
        if rounds > 0:
            asyncio.get_running_loop().call_soon(self._settle, rounds - 1)
            return
        self._jump_pending = False
        self._drop_cancelled()
        if self._sleepers:
            self._elapsed = max(self._elapsed, self._sleepers[0][0])
            self._wake_due()
        if self._sleepers:
            self._schedule_jump()

    def _wake_due(self) -> None:
        while self._sleepers and self._sleepers[0][0] <= self._elapsed:
            _, _, future = heapq.heappop(self._sleepers)
            if not future.done():
                future.set_result(None)

    def _drop_cancelled(self) -> None:
        while self._sleepers and self._sleepers[0][2].done():
            heapq.heappop(self._sleepers)


def fake_gateway() -> Gateway:
    """Return a gateway on the fake provider, as the seeded company and the job tests use."""
    return Gateway.fake()


def prompt(
    prompt_id: str,
    *,
    version: int = 1,
    tier: str = "fast",
    purpose: str = "answer",
    variables: Sequence[str] = (),
    system: str = "You answer briefly.",
    user: str | None = None,
) -> PromptTemplate:
    """Return a prompt as if read from its file.

    Args:
        prompt_id: Its id.
        version: Its version.
        tier: The tier it is written for.
        purpose: What it is for.
        variables: Its variables; the user block places each once when `user` is omitted.
        system: The system block.
        user: The user block; one line per variable when omitted.

    Returns:
        The prompt.
    """
    body = user if user is not None else "\n".join(f"{{{{{name}}}}}" for name in variables)
    lines = [
        "---",
        f"id: {prompt_id}",
        f"version: {version}",
        f"tier: {tier}",
        f"purpose: {purpose}",
        f"variables: [{', '.join(variables)}]",
        "description: A prompt of a test.",
        "---",
        "[system]",
        system,
    ]
    if body:
        lines += ["[user]", body]
    return parse_prompt(("\n".join(lines) + "\n").encode(), f"{prompt_id}.md")


def prompts_with(*templates: PromptTemplate) -> PromptRegistry:
    """Return the package's prompts and these, which may replace one of the same id."""
    package = PromptRegistry.load()
    added = {template.id for template in templates}
    kept = [package.template(prompt_id) for prompt_id in package.ids() if prompt_id not in added]
    return PromptRegistry([*kept, *templates])
