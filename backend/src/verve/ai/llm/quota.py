"""The quota scheduler: a call goes to a model only when every one of its limits admits it.

Per model, from the registry (lowered for the process by what the provider's headers report):

- RPM and TPM as sliding 60-second windows: a log of reservations, so no 60-second window ever
  holds more than the limit (a token bucket that starts full would allow twice as much);
- RPD and TPD as counters of the ticker's UTC day;
- for a provider that counts neurons (Workers AI), the account's neurons of the day;
- for `background` and `eval` calls, the same daily counters once more, capped at the share of
  each daily limit that `interactive` calls do not keep for themselves (60% with the registry's
  40% reserve), so people can still ask after a long batch job.

`reserve` takes the estimate from every window and counter at once, or not at all. When a limit
does not admit it, the wait is the time until every one would: a wait within the call's slack
(its deadline, less the model's expected latency) is slept on the ticker and the take tried again;
a longer one raises `QuotaWait`, and the gateway moves to the tier's next model or, when none fits,
raises `QuotaExhausted` with the smallest wait. A model cooling down after a provider's 429 waits
the same way, except that an `interactive` call never waits longer than the retry policy's
`retry_after_max` for it: past that it moves on at once, as the call that met the 429 did, so a
person is answered by the next model, or told the assistant is busy, instead of waiting out the
cool-down. `Reservation.settle` replaces the estimate with the usage the provider reports;
`release` gives back a reservation that never reached the provider.

Stores: `MemoryQuotaStore` keeps the windows and counters in this process; `RedisQuotaStore` shares
them between processes (keys `verve:quota:<model>:<limit>:<window>`, sorted sets for the minute
windows, one atomic Lua script for a take); `FallbackQuotaStore` keeps counting in this process
while Redis cannot be reached, so an outage does not stop the AI features. Windows run on wall
seconds advanced by the ticker, so virtual time in tests moves them as it moves everything else.
"""

import itertools
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final, Protocol

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from verve.ai.llm.providers.base import RateLimitHeaders
from verve.ai.llm.registry import Limits, ModelRegistry, ModelSpec
from verve.ai.llm.types import BudgetClass, Message, ToolSpec
from verve.core.clock import Ticker

WINDOW_SECONDS: Final = 60.0
DAY_SECONDS: Final = 86_400.0
# The latency a call is assumed to take when its slack is worked out.
EXPECTED_LATENCY_SECONDS: Final = 3.0
# Added to every wait, so a take tried after it finds the window moved on.
WAIT_MARGIN_SECONDS: Final = 0.001
# A counter outlives its day by this much, so a late settle still finds it.
COUNTER_GRACE_SECONDS: Final = 3_600
KEY_PREFIX: Final = "verve:quota"
MINUTE: Final = "60s"
CHARACTERS_PER_TOKEN: Final = 4
TOKENS_PER_MESSAGE: Final = 4
TOKENS_PER_MILLION: Final = 1_000_000
# What a shared store raises while it cannot be reached.
SHARED_STORE_ERRORS: Final = (RedisError, OSError)

log = structlog.get_logger(__name__)


class CheckKind(StrEnum):
    """How a limit counts."""

    WINDOW = "window"  # a sliding 60-second window of reservations
    COUNTER = "counter"  # a counter of the day


@dataclass(frozen=True, slots=True)
class Check:
    """One limit a reservation must fit.

    Attributes:
        kind: How the limit counts.
        name: The limit, such as `tpm`, `rpd_noninteractive` or `neurons`.
        key: Where its count is kept.
        limit: The most it admits.
        amount: What the reservation takes from it.
    """

    kind: CheckKind
    name: str
    key: str
    limit: float
    amount: float


class QuotaStore(Protocol):
    """Where windows and counters are kept."""

    async def take(
        self, checks: Sequence[Check], *, member: str, now: float, day_left: float
    ) -> float:
        """Take every check's amount if all admit it now, and return 0; else take nothing.

        Returns:
            0 when taken; otherwise the seconds until every check would admit it (`math.inf`
            when one never will).
        """

    async def put(self, checks: Sequence[Check], *, member: str, at: float) -> None:
        """Add every check's amount without asking, a window entry dated `at`."""

    async def remove(self, checks: Sequence[Check], *, member: str) -> None:
        """Take back what `put` or `take` added for `member`."""

    async def used(self, check: Check, *, now: float) -> float:
        """Return what the check's window or counter holds now."""


class MemoryQuotaStore:
    """Windows and counters in this process's memory."""

    def __init__(self) -> None:
        self._windows: dict[str, list[tuple[float, str, float]]] = {}
        self._counters: dict[str, float] = {}

    async def take(
        self, checks: Sequence[Check], *, member: str, now: float, day_left: float
    ) -> float:
        """Take every check's amount if all admit it now; else return the wait."""
        return self.take_now(checks, member=member, now=now, day_left=day_left)

    def take_now(
        self, checks: Sequence[Check], *, member: str, now: float, day_left: float
    ) -> float:
        """`take`, without awaiting: memory needs no I/O."""
        wait = max((self._wait(check, now, day_left) for check in checks), default=0.0)
        if wait == 0.0:
            self.put_now(checks, member=member, at=now)
        return wait

    async def put(self, checks: Sequence[Check], *, member: str, at: float) -> None:
        """Add every check's amount without asking."""
        self.put_now(checks, member=member, at=at)

    def put_now(self, checks: Sequence[Check], *, member: str, at: float) -> None:
        """`put`, without awaiting."""
        for check in checks:
            if check.kind is CheckKind.WINDOW:
                self._windows.setdefault(check.key, []).append((at, member, check.amount))
            else:
                self._counters[check.key] = self._counters.get(check.key, 0.0) + check.amount

    async def remove(self, checks: Sequence[Check], *, member: str) -> None:
        """Take back what was added for `member`."""
        self.remove_now(checks, member=member)

    def remove_now(self, checks: Sequence[Check], *, member: str) -> None:
        """`remove`, without awaiting."""
        for check in checks:
            if check.kind is CheckKind.WINDOW:
                entries = self._windows.get(check.key, [])
                self._windows[check.key] = [entry for entry in entries if entry[1] != member]
            else:
                self._counters[check.key] = self._counters.get(check.key, 0.0) - check.amount

    async def used(self, check: Check, *, now: float) -> float:
        """Return what the check's window or counter holds now."""
        return self.used_now(check, now=now)

    def used_now(self, check: Check, *, now: float) -> float:
        """`used`, without awaiting."""
        if check.kind is CheckKind.COUNTER:
            return self._counters.get(check.key, 0.0)
        return sum(amount for _, amount in self._live(check.key, now))

    def _live(self, key: str, now: float) -> list[tuple[float, float]]:
        # Entries leave the window 60 seconds after they were taken; old ones are dropped here.
        entries = [entry for entry in self._windows.get(key, []) if entry[0] > now - WINDOW_SECONDS]
        self._windows[key] = entries
        return sorted((at, amount) for at, _, amount in entries)

    def _wait(self, check: Check, now: float, day_left: float) -> float:
        if check.amount > check.limit:
            return math.inf
        if check.kind is CheckKind.COUNTER:
            used = self._counters.get(check.key, 0.0)
            return 0.0 if used + check.amount <= check.limit else day_left
        live = self._live(check.key, now)
        excess = sum(amount for _, amount in live) + check.amount - check.limit
        if excess <= 0:
            return 0.0
        # The window admits the amount once enough of its oldest entries have left it.
        for at, amount in live:
            excess -= amount
            if excess <= 0:
                return at + WINDOW_SECONDS - now + WAIT_MARGIN_SECONDS
        return math.inf


# One take, atomic: every check admits the amount or nothing is taken. KEYS are the checks' keys;
# ARGV holds now, the seconds left in the day and the member, then kind, limit and amount for
# each check. A window entry is `<member>:<amount>` scored by its time. Returns the wait, as text
# (a Lua number would come back cut to an integer): "0" when taken, "-1" when never.
TAKE_SCRIPT: Final = """
local now = tonumber(ARGV[1])
local day_left = tonumber(ARGV[2])
local member = ARGV[3]
local wait = 0
local function amount_of(entry)
  return tonumber(string.match(entry, ':([^:]+)$'))
end
for i, key in ipairs(KEYS) do
  local base = 3 + (i - 1) * 3
  local kind, limit, amount = ARGV[base + 1], tonumber(ARGV[base + 2]), tonumber(ARGV[base + 3])
  local this_wait = 0
  if amount > limit then
    this_wait = -1
  elseif kind == 'window' then
    redis.call('ZREMRANGEBYSCORE', key, '-inf', now - 60)
    local entries = redis.call('ZRANGE', key, 0, -1, 'WITHSCORES')
    local total = 0
    for j = 1, #entries, 2 do total = total + amount_of(entries[j]) end
    local excess = total + amount - limit
    if excess > 0 then
      for j = 1, #entries, 2 do
        excess = excess - amount_of(entries[j])
        if excess <= 0 then
          this_wait = tonumber(entries[j + 1]) + 60 - now + 0.001
          break
        end
      end
    end
  else
    local used = tonumber(redis.call('GET', key) or '0')
    if used + amount > limit then this_wait = day_left end
  end
  if this_wait < 0 or wait < 0 then wait = -1 elseif this_wait > wait then wait = this_wait end
end
if wait ~= 0 then return tostring(wait) end
for i, key in ipairs(KEYS) do
  local base = 3 + (i - 1) * 3
  local kind, amount = ARGV[base + 1], ARGV[base + 3]
  if kind == 'window' then
    redis.call('ZADD', key, now, member .. ':' .. amount)
    redis.call('EXPIRE', key, 120)
  else
    redis.call('INCRBYFLOAT', key, amount)
    redis.call('EXPIRE', key, math.ceil(day_left) + 3600)
  end
end
return '0'
"""


class RedisQuotaStore:
    """Windows and counters in Redis, shared by every process of the stack.

    Args:
        client: The Redis client.
    """

    def __init__(self, client: Redis) -> None:
        self._client = client
        self._take = client.register_script(TAKE_SCRIPT)

    async def take(
        self, checks: Sequence[Check], *, member: str, now: float, day_left: float
    ) -> float:
        """Take every check's amount if all admit it now; else return the wait."""
        if not checks:
            return 0.0
        arguments: list[str] = [repr(now), repr(day_left), member]
        for check in checks:
            arguments += [check.kind.value, _number(check.limit), _number(check.amount)]
        answer = await self._take(keys=[check.key for check in checks], args=arguments)
        wait = float(answer.decode() if isinstance(answer, bytes) else answer)
        return math.inf if wait < 0 else wait

    async def put(self, checks: Sequence[Check], *, member: str, at: float) -> None:
        """Add every check's amount without asking."""
        async with self._client.pipeline(transaction=True) as pipe:
            for check in checks:
                if check.kind is CheckKind.WINDOW:
                    pipe.zadd(check.key, {_entry(member, check.amount): at})
                    pipe.expire(check.key, 2 * int(WINDOW_SECONDS))
                else:
                    pipe.incrbyfloat(check.key, check.amount)
            await pipe.execute()

    async def remove(self, checks: Sequence[Check], *, member: str) -> None:
        """Take back what was added for `member`."""
        async with self._client.pipeline(transaction=True) as pipe:
            for check in checks:
                if check.kind is CheckKind.WINDOW:
                    pipe.zrem(check.key, _entry(member, check.amount))
                else:
                    pipe.incrbyfloat(check.key, -check.amount)
            await pipe.execute()

    async def used(self, check: Check, *, now: float) -> float:
        """Return what the check's window or counter holds now."""
        if check.kind is CheckKind.COUNTER:
            value = await self._client.get(check.key)
            return 0.0 if value is None else float(value)
        entries = await self._client.zrangebyscore(check.key, f"({now - WINDOW_SECONDS}", "+inf")
        texts = (entry.decode() if isinstance(entry, bytes) else str(entry) for entry in entries)
        return sum(float(text.rsplit(":", 1)[1]) for text in texts)


class FallbackQuotaStore:
    """A shared store that falls back to this process's memory while it cannot be reached.

    When Redis is down, calls go on under per-process limits (as without Redis) instead of
    failing; the provider's own 429s still hold the line. Each fallback is logged.

    Args:
        shared: The shared store.
        local: The store used while the shared one fails.
    """

    def __init__(self, shared: QuotaStore, local: MemoryQuotaStore | None = None) -> None:
        self._shared = shared
        self._local = local or MemoryQuotaStore()

    async def take(
        self, checks: Sequence[Check], *, member: str, now: float, day_left: float
    ) -> float:
        """Take from the shared store, or from memory while it fails."""
        try:
            return await self._shared.take(checks, member=member, now=now, day_left=day_left)
        except SHARED_STORE_ERRORS as exc:
            _log_fallback(exc)
            return self._local.take_now(checks, member=member, now=now, day_left=day_left)

    async def put(self, checks: Sequence[Check], *, member: str, at: float) -> None:
        """Add to the shared store, or to memory while it fails."""
        try:
            await self._shared.put(checks, member=member, at=at)
        except SHARED_STORE_ERRORS as exc:
            _log_fallback(exc)
            self._local.put_now(checks, member=member, at=at)

    async def remove(self, checks: Sequence[Check], *, member: str) -> None:
        """Take back from both: a reservation may have been taken from either."""
        self._local.remove_now(checks, member=member)
        try:
            await self._shared.remove(checks, member=member)
        except SHARED_STORE_ERRORS as exc:
            _log_fallback(exc)

    async def used(self, check: Check, *, now: float) -> float:
        """Return what the shared store holds, or memory while it fails."""
        try:
            return await self._shared.used(check, now=now)
        except SHARED_STORE_ERRORS as exc:
            _log_fallback(exc)
            return self._local.used_now(check, now=now)


def _log_fallback(exc: BaseException) -> None:
    log.warning("quota_store_unavailable", error=type(exc).__name__)


class WallTime:
    """Unix seconds as the ticker moves them, so virtual time in tests moves the windows too.

    The start is the ticker's own instant when it has one (a test's manual ticker), else the
    system's clock; from then on only the ticker moves it.

    Args:
        ticker: Real time.
    """

    def __init__(self, ticker: Ticker) -> None:
        self._ticker = ticker
        self._wall_start = _wall_start(ticker)
        self._ticker_start = ticker.monotonic()

    def now(self) -> float:
        """Return the Unix seconds now."""
        return self._wall_start + (self._ticker.monotonic() - self._ticker_start)

    def day_left(self) -> float:
        """Return the seconds until the next UTC midnight."""
        return DAY_SECONDS - (self.now() % DAY_SECONDS)


class QuotaWait(Exception):
    """No limit of the model admits the call within its slack.

    Args:
        model: The model.
        wait: The seconds until it would; `math.inf` when it never will.
    """

    def __init__(self, model: str, wait: float) -> None:
        self.model = model
        self.wait = wait
        super().__init__(f"The model {model} has no quota for this call yet.")


@dataclass(frozen=True, slots=True)
class Estimate:
    """What a call is expected to use.

    Attributes:
        tokens: Tokens in and out.
        neurons: Workers AI neurons.
    """

    tokens: int = 0
    neurons: float = 0.0


@dataclass(slots=True)
class Reservation:
    """What one call took from a model's limits, until the provider says what it used.

    Attributes:
        model: The model.
        member: The reservation's name in the windows.
        at: When it was taken, in the scheduler's wall seconds.
        checks: What it took, by limit.
    """

    model: str
    member: str
    at: float
    checks: list[Check]
    _scheduler: "QuotaScheduler" = field(repr=False)
    _open: bool = True

    async def settle(self, *, tokens: int | None = None, neurons: float | None = None) -> None:
        """Replace the estimate with the reported usage; a value left out keeps the estimate."""
        if not self._open:
            return
        self._open = False
        corrected = [_corrected(check, tokens, neurons) for check in self.checks]
        changed = [pair for pair in zip(self.checks, corrected, strict=True) if pair[0] != pair[1]]
        if changed:
            old, new = [pair[0] for pair in changed], [pair[1] for pair in changed]
            await self._scheduler.replace(old, new, member=self.member, at=self.at)

    async def release(self) -> None:
        """Give everything back: the call never reached the provider."""
        if not self._open:
            return
        self._open = False
        await self._scheduler.give_back(self.checks, member=self.member)


class QuotaScheduler:
    """Admits calls to models within their limits, waiting when the wait fits the call.

    Args:
        registry: The models and their limits, and the interactive reserve.
        store: Where windows and counters are kept.
        ticker: Real time.
    """

    def __init__(self, registry: ModelRegistry, store: QuotaStore, ticker: Ticker) -> None:
        self._registry = registry
        self._store = store
        self._ticker = ticker
        # This process's own view, for the usage card's minute windows.
        self._mirror = store if isinstance(store, MemoryQuotaStore) else MemoryQuotaStore()
        self._limits: dict[str, Limits] = {}
        self._cooldowns: dict[str, float] = {}
        self._members = itertools.count(1)
        self._process = f"{id(self):x}"
        self._wall = WallTime(ticker)

    def now(self) -> float:
        """Return the wall seconds the windows run on: Unix time, advanced by the ticker."""
        return self._wall.now()

    def day_left(self) -> float:
        """Return the seconds until the next UTC midnight, when the daily counters start again."""
        return self._wall.day_left()

    def limits(self, model: ModelSpec) -> Limits:
        """Return the model's limits in force: the registry's, or lower ones the provider sent."""
        return self._limits.get(model.id, model.limits)

    def cool_down(self, model: ModelSpec, seconds: float) -> None:
        """Keep a model off for `seconds`, as a 429's `retry-after` asks."""
        until = self._ticker.monotonic() + seconds
        self._cooldowns[model.id] = max(until, self._cooldowns.get(model.id, 0.0))

    def cooling_for(self, model: ModelSpec) -> float:
        """Return the seconds left of the model's cool-down; 0 when it has none."""
        return max(0.0, self._cooldowns.get(model.id, 0.0) - self._ticker.monotonic())

    async def reserve(
        self,
        model: ModelSpec,
        estimate: Estimate,
        *,
        budget_class: BudgetClass,
        deadline: float,
    ) -> Reservation:
        """Take the estimate from the model's limits, waiting while the wait fits the slack.

        Args:
            model: The model.
            estimate: What the call is expected to use.
            budget_class: Whose share of the daily limits it uses.
            deadline: When the call must be answered, in ticker seconds.

        Returns:
            The reservation; settle or release it.

        Raises:
            QuotaWait: If the model cannot admit the call within its slack, or, for an
                `interactive` call, if the model cools down for longer than `retry_after_max`.
        """
        checks = self.checks(model, estimate, budget_class)
        interactive = budget_class is BudgetClass.INTERACTIVE
        while True:
            member = f"{self._process}-{next(self._members)}"
            now = self.now()
            wait = self.cooling_for(model)
            if interactive and wait > self._registry.retries.retry_after_max:
                raise QuotaWait(model.id, wait)
            if wait == 0.0:
                wait = await self._store.take(
                    checks, member=member, now=now, day_left=self.day_left()
                )
            if wait == 0.0:
                if self._mirror is not self._store:
                    self._mirror.put_now(checks, member=member, at=now)
                return Reservation(model.id, member, now, checks, self)
            slack = deadline - self._ticker.monotonic() - EXPECTED_LATENCY_SECONDS
            if wait > slack:
                raise QuotaWait(model.id, wait)
            await self._ticker.sleep(wait)

    def checks(
        self, model: ModelSpec, estimate: Estimate, budget_class: BudgetClass
    ) -> list[Check]:
        """Return the limits a call to the model must fit, with what it takes from each."""
        limits = self.limits(model)
        day = self._ticker.utc_day().isoformat()
        shared = 1.0 - self._registry.interactive_reserve
        background = budget_class is not BudgetClass.INTERACTIVE
        tokens = float(estimate.tokens)
        checks: list[Check] = []
        for name, limit, amount, window in (
            ("rpm", limits.rpm, 1.0, MINUTE),
            ("tpm", limits.tpm, tokens, MINUTE),
            ("rpd", limits.rpd, 1.0, day),
            ("tpd", limits.tpd, tokens, day),
        ):
            if limit is None:
                continue
            kind = CheckKind.WINDOW if window == MINUTE else CheckKind.COUNTER
            checks.append(Check(kind, name, _key(model.id, name, window), limit, amount))
            if background and kind is CheckKind.COUNTER:
                shared_name = f"{name}_noninteractive"
                key = _key(model.id, shared_name, day)
                checks.append(Check(kind, shared_name, key, limit * shared, amount))
        provider = self._registry.providers.get(model.provider)
        neurons = None if provider is None else provider.daily_neurons
        if neurons is not None and model.neurons_per_million_tokens is not None:
            daily: list[tuple[str, float]] = [("neurons", float(neurons))]
            if background:
                daily.append(("neurons_noninteractive", neurons * shared))
            for name, cap in daily:
                key = _key(model.provider, name, day)
                checks.append(Check(CheckKind.COUNTER, name, key, cap, estimate.neurons))
        return checks

    async def replace(
        self, old: Sequence[Check], new: Sequence[Check], *, member: str, at: float
    ) -> None:
        """Swap a reservation's amounts for others, keeping its time in the windows."""
        for store in self._stores():
            await store.remove(old, member=member)
            await store.put(new, member=member, at=at)

    async def give_back(self, checks: Sequence[Check], *, member: str) -> None:
        """Take a reservation out of every window and counter."""
        for store in self._stores():
            await store.remove(checks, member=member)

    async def observe(self, model: ModelSpec, headers: RateLimitHeaders | None) -> None:
        """Correct the limits and counts from a provider's rate-limit headers.

        A limit lower than the one in force replaces it for the process (logged as
        `quota_limit_changed`); a remaining count lower than the scheduler's own lowers it.
        """
        if headers is None:
            return
        limits = self.limits(model)
        lowered = {
            "rpd": _lower(limits.rpd, headers.limit_requests),
            "tpm": _lower(limits.tpm, headers.limit_tokens),
        }
        for name, value in lowered.items():
            if value is not None:
                log.info(
                    "quota_limit_changed",
                    model=model.id,
                    limit=name,
                    old=getattr(limits, name),
                    new=value,
                )
        changes = {name: value for name, value in lowered.items() if value is not None}
        if changes:
            limits = Limits(**{**limits.as_dict(), **changes})
            self._limits[model.id] = limits
        await self._catch_up(model, limits, headers)

    def minute_left(self, model: ModelSpec) -> tuple[int | None, int | None]:
        """Return the requests and tokens this process's minute windows still admit."""
        limits = self.limits(model)
        now = self.now()
        left: list[int | None] = []
        for name, limit in (("rpm", limits.rpm), ("tpm", limits.tpm)):
            if limit is None:
                left.append(None)
                continue
            check = Check(CheckKind.WINDOW, name, _key(model.id, name, MINUTE), limit, 0.0)
            left.append(max(0, math.floor(limit - self._mirror.used_now(check, now=now))))
        return left[0], left[1]

    def requests_left_today(self, model: ModelSpec) -> int | None:
        """Return the requests this process sees left of the model's day; `None` without a limit.

        The count is lowered from the provider's remaining-requests header (`observe`), so it
        includes calls this process never made with the same credentials.
        """
        limit = self.limits(model).rpd
        if limit is None:
            return None
        day = self._ticker.utc_day().isoformat()
        check = Check(CheckKind.COUNTER, "rpd", _key(model.id, "rpd", day), limit, 0.0)
        return max(0, math.floor(limit - self._mirror.used_now(check, now=self.now())))

    def headroom(self, model: ModelSpec) -> tuple[float, float]:
        """Return what this process sees left of the model's minute tokens and day's requests.

        A limit the model does not have counts as unlimited (`math.inf`).
        """
        limits = self.limits(model)
        now = self.now()
        day = self._ticker.utc_day().isoformat()
        left: list[float] = []
        for name, limit, window, kind in (
            ("tpm", limits.tpm, MINUTE, CheckKind.WINDOW),
            ("rpd", limits.rpd, day, CheckKind.COUNTER),
        ):
            if limit is None:
                left.append(math.inf)
                continue
            check = Check(kind, name, _key(model.id, name, window), limit, 0.0)
            left.append(max(0.0, limit - self._mirror.used_now(check, now=now)))
        return left[0], left[1]

    async def _catch_up(self, model: ModelSpec, limits: Limits, headers: RateLimitHeaders) -> None:
        # The provider counts calls this process never saw (another process, or a restart):
        # an entry of the difference brings the scheduler's count up to the provider's.
        now = self.now()
        day = self._ticker.utc_day().isoformat()
        catching: list[tuple[Check, float, float]] = []
        if limits.rpd is not None and headers.remaining_requests is not None:
            check = Check(CheckKind.COUNTER, "rpd", _key(model.id, "rpd", day), limits.rpd, 0.0)
            catching.append((check, headers.remaining_requests, now))
        if limits.tpm is not None and headers.remaining_tokens is not None:
            check = Check(CheckKind.WINDOW, "tpm", _key(model.id, "tpm", MINUTE), limits.tpm, 0.0)
            reset = headers.reset_tokens if headers.reset_tokens is not None else WINDOW_SECONDS
            at = now - WINDOW_SECONDS + min(reset, WINDOW_SECONDS)
            catching.append((check, headers.remaining_tokens, at))
        for check, remaining, at in catching:
            own_left = check.limit - await self._store.used(check, now=now)
            if remaining < own_left:
                extra = Check(check.kind, check.name, check.key, check.limit, own_left - remaining)
                member = f"{self._process}-seen-{next(self._members)}"
                for store in self._stores():
                    await store.put([extra], member=member, at=at)

    def _stores(self) -> list[QuotaStore]:
        if self._mirror is self._store:
            return [self._store]
        return [self._store, self._mirror]


def chat_estimate(
    messages: Sequence[Message], tools: Sequence[ToolSpec], max_output_tokens: int
) -> int:
    """Return a chat call's expected tokens.

    That is the text's characters / 4, 4 per message, the tools' schemas / 4 and the longest
    answer.
    """
    characters = sum(len(message.content) for message in messages)
    schema: list[Any] = [tool.model_dump(mode="json") for tool in tools]
    tool_characters = len(json.dumps(schema)) if tools else 0
    return (
        math.ceil(characters / CHARACTERS_PER_TOKEN)
        + TOKENS_PER_MESSAGE * len(messages)
        + math.ceil(tool_characters / CHARACTERS_PER_TOKEN)
        + max_output_tokens
    )


def neurons_for(model: ModelSpec, tokens: int) -> float:
    """Return the neurons `tokens` bge tokens cost on the model; none without a rate."""
    rate = model.neurons_per_million_tokens
    return 0.0 if rate is None else tokens * rate / TOKENS_PER_MILLION


def _key(owner: str, limit: str, window: str) -> str:
    return f"{KEY_PREFIX}:{owner}:{limit}:{window}"


def _lower(current: int | None, reported: int | None) -> int | None:
    """Return the reported limit when it is lower than the one in force, else `None`."""
    if reported is None or reported <= 0:
        return None
    return reported if current is None or reported < current else None


def _corrected(check: Check, tokens: int | None, neurons: float | None) -> Check:
    """Return a check with the reported amount in place of the estimate, where it applies."""
    if check.name.startswith("neurons"):
        value = neurons
    elif check.name.startswith(("tpm", "tpd")):
        value = None if tokens is None else float(tokens)
    else:
        value = None
    if value is None:
        return check
    return Check(check.kind, check.name, check.key, check.limit, value)


def _entry(member: str, amount: float) -> str:
    return f"{member}:{_number(amount)}"


def _number(value: float) -> str:
    """Return a number as Redis and Lua read it back: whole numbers without a fraction."""
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _wall_start(ticker: Ticker) -> float:
    """Return the Unix time the ticker's time starts from: its own instant, when it has one."""
    instant = getattr(ticker, "now", None)
    if callable(instant):
        value = instant()
        if isinstance(value, datetime):
            return value.timestamp()
    return datetime.now(UTC).timestamp()
