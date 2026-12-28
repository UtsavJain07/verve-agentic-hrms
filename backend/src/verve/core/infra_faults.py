"""Injected infrastructure faults: a Redis outage and a slow database, in tests and development.

`INFRA_FAULTS` lists them, separated by `;`:

- `redis:down`: every Redis call fails as if the server were unreachable, so the memory fallbacks
  engage;
- `db:latency=<ms>`: each session taken from the main pool waits that many milliseconds first
  (at most 5,000).

The settings parse the variable at startup (`parse_infra_faults`) and refuse it outside the dev
and test profiles; a process announces the faults it acts out (`announce_infra_faults`, logged as
`infra_fault_active`). The types live here, below the Redis connector and the database helpers
that act the faults out.
"""

import re
from dataclasses import dataclass
from typing import Final

import structlog

# A latency longer than this would only ever hit the pool's own timeout.
MAX_DB_LATENCY_MS: Final = 5000
SEPARATOR: Final = ";"
REDIS_DOWN: Final = "redis:down"
DB_LATENCY: Final = re.compile(r"db:latency=([0-9]{1,4})")
GRAMMAR: Final = f"{REDIS_DOWN} or db:latency=<ms> (1 to {MAX_DB_LATENCY_MS}), separated by ;"

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class InfraFaults:
    """The infrastructure faults in place for a process; empty (and false) when there are none.

    Attributes:
        redis_down: Whether every Redis call fails as a connection error.
        db_latency_ms: How long each main-pool session waits before it starts; 0 for no wait.
    """

    redis_down: bool = False
    db_latency_ms: int = 0

    def __bool__(self) -> bool:
        return self.redis_down or self.db_latency_ms > 0


NO_INFRA_FAULTS: Final = InfraFaults()


def parse_infra_faults(text: str | None) -> InfraFaults:
    """Read `INFRA_FAULTS`: items separated by `;` (see the module's docstring).

    Spaces around an item and empty items are ignored; each fault may be named once.

    Args:
        text: The setting; `None` or blank for no fault.

    Returns:
        The faults.

    Raises:
        ValueError: An item is not one of the faults, a latency is out of range, or a fault is
            named twice. The message gives the item's position and the grammar, not the text.
    """
    redis_down = False
    latency: int | None = None
    items = [item.strip() for item in (text or "").split(SEPARATOR)]
    for position, item in enumerate(items, start=1):
        if not item:
            continue
        if item == REDIS_DOWN and not redis_down:
            redis_down = True
            continue
        found = DB_LATENCY.fullmatch(item)
        if found is not None and latency is None and 1 <= int(found.group(1)) <= MAX_DB_LATENCY_MS:
            latency = int(found.group(1))
            continue
        raise ValueError(f"INFRA_FAULTS item {position} is not valid: use {GRAMMAR}, each once.")
    return InfraFaults(redis_down=redis_down, db_latency_ms=latency or 0)


def describe_infra_faults(faults: InfraFaults) -> list[str]:
    """Return the faults in place as `INFRA_FAULTS` items, such as `["db:latency=200"]`."""
    described = [REDIS_DOWN] if faults.redis_down else []
    if faults.db_latency_ms:
        described.append(f"db:latency={faults.db_latency_ms}")
    return described


def announce_infra_faults(faults: InfraFaults) -> None:
    """Log the faults a process acts out (`infra_fault_active`, a warning); nothing without any.

    Args:
        faults: The process's faults.
    """
    if faults:
        log.warning("infra_fault_active", faults=describe_infra_faults(faults))
