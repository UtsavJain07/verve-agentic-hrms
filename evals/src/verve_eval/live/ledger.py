"""The live runner's day ledger, its budget checks and its minute pacing.

The day ledger is `EVAL_RUNS_DIR/usage-<UTC date>.json`: `{model: {requests, input_tokens,
output_tokens}}`, every live run of the day adding to it, so two runs on one day share one budget.
After every model call it hears of, a run takes an exclusive lock on `usage-<UTC date>.lock`,
reads the file afresh, adds the call and replaces the file atomically (written to a temporary file
in the same folder, then renamed): two runs that day never lose each other's calls, and a crash
loses nothing it was told. Readers need no lock, as the file is only ever replaced whole.

Before each item, for each pinned model, with the item's estimate (`evals/live.yaml`), a run goes
on only while all of these hold:

- `requests + estimated requests <= share x rpd` and `tokens + estimated tokens <= share x tpd`,
  from the ledger: the run's side of the day;
- `requests left today - estimated requests >= (1 - share) x rpd`, from the provider's
  remaining-requests header (the gateway's day window), which counts the owner's own calls with the
  same key: the owner's side of the day;
- the run's own caps (`--max-requests`, `--max-tokens`), counted per model over the whole run,
  a resumed run's earlier starts included: the run keeps its use in its own folder
  (`<run_id>/usage.json`) and a resumed run starts from it.

Any failing check stops the run before the item: `stopped: daily_share` for the day's checks, with
the next UTC midnight as when the budget starts again, or `run_cap` for the run's own caps. A call
whose use could not be written to the ledger stops the run before its next item too (`ledger`):
the budget would no longer be known.

The checks are made before an item and its calls are counted after them, so two runs started at
once on one day could each begin one item past the share; live runs are meant to run one at a time.

Pacing keeps each model's last minute within `share x rpm` requests and `share x tpm` tokens,
counting the item's estimate, and sleeps until it fits (an empty window always admits the next
item).
"""

import fcntl
import json
import math
import os
import tempfile
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

MINUTE_SECONDS: Final = 60.0
LEDGER_PREFIX: Final = "usage-"
LOCK_SUFFIX: Final = ".lock"
OWNER_ONLY: Final = 0o600

StopReason = Literal["daily_share", "run_cap", "ledger"]


class ModelUsage(BaseModel):
    """One model's use in a day (or a run).

    Attributes:
        requests: The requests made.
        input_tokens: The tokens sent.
        output_tokens: The tokens received.
    """

    model_config = ConfigDict(extra="forbid")

    requests: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @property
    def tokens(self) -> int:
        """The tokens sent and received."""
        return self.input_tokens + self.output_tokens


class LedgerFile(RootModel[dict[str, ModelUsage]]):
    """The day ledger's file: each model's use that day."""


@dataclass(frozen=True, slots=True)
class Estimate:
    """What one item is expected to use of a model.

    Attributes:
        requests: The mean requests per item.
        tokens: The mean tokens (in and out) per item.
    """

    requests: float
    tokens: float


@dataclass(frozen=True, slots=True)
class ModelLimits:
    """A model's free limits, per minute and per day; `None` where there is none.

    Attributes:
        rpm: Requests a minute.
        rpd: Requests a day.
        tpm: Tokens a minute.
        tpd: Tokens a day.
    """

    rpm: int | None
    rpd: int | None
    tpm: int | None
    tpd: int | None


@dataclass(frozen=True, slots=True)
class Stop:
    """Why a run stops before an item.

    Attributes:
        reason: Which budget would be passed.
        model: The model whose budget it is.
        detail: What was checked, in numbers.
        resumes_at: When the budget starts again: the next UTC midnight for a day's budget,
            `None` for the run's own caps and for a ledger that could not be written.
    """

    reason: StopReason
    model: str
    detail: str
    resumes_at: datetime | None


def ledger_path(runs_dir: Path, day: date) -> Path:
    """Return the day ledger's file for a UTC day."""
    return runs_dir / f"{LEDGER_PREFIX}{day.isoformat()}.json"


def next_midnight(now: datetime) -> datetime:
    """Return the next UTC midnight after `now`."""
    return datetime.combine(now.astimezone(UTC).date() + timedelta(days=1), time(), UTC)


def lock_path(path: Path) -> Path:
    """Return the lock file beside a day ledger: `usage-<UTC date>.lock`."""
    return path.with_suffix(LOCK_SUFFIX)


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the day ledger's exclusive lock: other runs wait to read, add and replace it.

    Raises:
        OSError: If the lock file cannot be made or locked.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path(path), os.O_RDWR | os.O_CREAT, OWNER_ONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        # Closing the file releases the lock.
        os.close(descriptor)


def read_usage(path: Path) -> dict[str, ModelUsage]:
    """Return each model's use from a usage file (a day ledger or a run's); empty if none.

    Raises:
        ValueError: If the file is not a usage file.
    """
    if not path.exists():
        return {}
    return dict(LedgerFile.model_validate_json(path.read_text(encoding="utf-8")).root)


def write_usage(path: Path, usage: Mapping[str, ModelUsage]) -> None:
    """Replace a usage file atomically: written beside it, then renamed over it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {model: used.model_dump() for model, used in sorted(usage.items())}
    text = json.dumps(body, indent=2, sort_keys=True) + "\n"
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".usage-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def plus(used: ModelUsage, more: ModelUsage) -> ModelUsage:
    """Return two uses of a model added together."""
    return ModelUsage(
        requests=used.requests + more.requests,
        input_tokens=used.input_tokens + more.input_tokens,
        output_tokens=used.output_tokens + more.output_tokens,
    )


class DayLedger:
    """The day's use of each model by live runs, kept in its file.

    Args:
        path: The ledger's file; read when it exists.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._usage = read_usage(path)

    def usage(self, model: str) -> ModelUsage:
        """Return a model's use so far today."""
        return self._usage.get(model, ModelUsage())

    def add(self, model: str, *, input_tokens: int, output_tokens: int, requests: int = 1) -> None:
        """Add calls to a model's use: read afresh, added and replaced under the lock."""
        more = ModelUsage(requests=requests, input_tokens=input_tokens, output_tokens=output_tokens)
        self.add_all({model: more})

    def add_all(self, calls: Mapping[str, ModelUsage]) -> None:
        """Add each model's calls at once: read afresh, added and replaced under the lock.

        Raises:
            OSError: If the lock or the file cannot be written.
            ValueError: If the file is no longer a ledger.
        """
        with locked(self.path):
            self._usage = read_usage(self.path)
            for model, more in calls.items():
                self._usage[model] = plus(self.usage(model), more)
            write_usage(self.path, self._usage)

    def as_dict(self) -> dict[str, dict[str, int]]:
        """Return the ledger as its file holds it."""
        return {model: usage.model_dump() for model, usage in sorted(self._usage.items())}


@dataclass(slots=True)
class RunUsage:
    """What a run has used of each model, for its own caps.

    Attributes:
        models: Each model's use by this run.
    """

    models: dict[str, ModelUsage] = field(default_factory=dict)

    def add(self, model: str, *, input_tokens: int, output_tokens: int) -> None:
        """Add one call."""
        more = ModelUsage(requests=1, input_tokens=input_tokens, output_tokens=output_tokens)
        self.models[model] = plus(self.models.get(model, ModelUsage()), more)


@dataclass(frozen=True, slots=True)
class Budget:
    """The checks a live run makes before each item.

    Attributes:
        share: The share of each model's limits the run may use (`EVAL_LIVE_SHARE`).
        limits: Each pinned model's limits.
        max_requests: The run's cap on requests per model; `None` for none.
        max_tokens: The run's cap on tokens per model; `None` for none.
    """

    share: float
    limits: Mapping[str, ModelLimits]
    max_requests: int | None = None
    max_tokens: int | None = None

    def check(  # noqa: PLR0913 - keyword-only: what is known of the model's day and run
        self,
        model: str,
        estimate: Estimate,
        *,
        today: ModelUsage,
        run: ModelUsage,
        requests_left_today: int | None,
        now: datetime,
    ) -> Stop | None:
        """Return why the next item may not start on `model`, or `None` when it may."""
        limits = self.limits[model]
        midnight = next_midnight(now)
        if limits.rpd is not None and today.requests + estimate.requests > self.share * limits.rpd:
            detail = (
                f"requests {today.requests} + {estimate.requests:g} > {self.share:g} x {limits.rpd}"
            )
            return Stop("daily_share", model, detail, midnight)
        if limits.tpd is not None and today.tokens + estimate.tokens > self.share * limits.tpd:
            detail = f"tokens {today.tokens} + {estimate.tokens:g} > {self.share:g} x {limits.tpd}"
            return Stop("daily_share", model, detail, midnight)
        if limits.rpd is not None and requests_left_today is not None:
            floor = (1 - self.share) * limits.rpd
            if requests_left_today - estimate.requests < floor:
                detail = (
                    f"requests left today {requests_left_today} - {estimate.requests:g} < "
                    f"{1 - self.share:g} x {limits.rpd}"
                )
                return Stop("daily_share", model, detail, midnight)
        return self._run_cap(model, estimate, run)

    def _run_cap(self, model: str, estimate: Estimate, run: ModelUsage) -> Stop | None:
        if self.max_requests is not None and run.requests + estimate.requests > self.max_requests:
            detail = f"run requests {run.requests} + {estimate.requests:g} > {self.max_requests}"
            return Stop("run_cap", model, detail, None)
        if self.max_tokens is not None and run.tokens + estimate.tokens > self.max_tokens:
            detail = f"run tokens {run.tokens} + {estimate.tokens:g} > {self.max_tokens}"
            return Stop("run_cap", model, detail, None)
        return None

    def admits_call(self, run: ModelUsage) -> bool:
        """Whether the run's caps admit another call on a model it has used this much."""
        if self.max_requests is not None and run.requests >= self.max_requests:
            return False
        return self.max_tokens is None or run.tokens < self.max_tokens


class MinuteWindow:
    """A model's calls in the last minute, to keep a run within its share of the minute limits.

    Args:
        requests_per_minute: The requests a minute the run may make; `None` for no limit.
        tokens_per_minute: The tokens a minute the run may use; `None` for no limit.
        clock: Monotonic seconds.
    """

    def __init__(
        self,
        requests_per_minute: float | None,
        tokens_per_minute: float | None,
        clock: Callable[[], float],
    ) -> None:
        self._requests = requests_per_minute
        self._tokens = tokens_per_minute
        self._clock = clock
        self._calls: deque[tuple[float, int]] = deque()

    def add(self, tokens: int) -> None:
        """Count one call made now."""
        self._calls.append((self._clock(), tokens))

    def wait_for(self, estimate: Estimate) -> float:
        """Return the seconds to wait before an item with this estimate fits the window."""
        now = self._clock()
        self._forget(now)
        waited = 0.0
        calls = list(self._calls)
        while calls and not self._fits(calls, estimate):
            oldest, _ = calls.pop(0)
            waited = max(waited, oldest + MINUTE_SECONDS - now)
        return max(0.0, waited)

    def _fits(self, calls: list[tuple[float, int]], estimate: Estimate) -> bool:
        if self._requests is not None and len(calls) + estimate.requests > self._requests:
            return False
        used = sum(tokens for _, tokens in calls)
        return self._tokens is None or used + estimate.tokens <= self._tokens

    def _forget(self, now: float) -> None:
        while self._calls and self._calls[0][0] <= now - MINUTE_SECONDS:
            self._calls.popleft()


def share_of(limit: int | None, share: float) -> float | None:
    """Return a share of a limit, rounded down to whole units; `None` for no limit."""
    return None if limit is None else float(math.floor(limit * share))
