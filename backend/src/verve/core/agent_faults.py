"""Injected faults for the assistant's runs: crashes and slow steps, in tests and development.

`AGENT_FAULTS` lists them, separated by `;`:

- `crash_after_commit` or `crash_after_commit:<tool>`: an approved action's execution commits,
  then the process acts as if it were killed (`SimulatedCrash`), for every tool or one tool;
- `crash_in_node:<node>`: the run crashes when the graph reaches that step;
- `slow_node:<node>:<seconds>`: that step waits the given seconds before it runs.

The settings parse the variable at startup (`parse_agent_faults`) and refuse it outside the dev and
test profiles. The types live here, below every package that acts the faults out, so the tools,
the graph and the runs read the same value.
"""

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

# A step or tool name: what the graph and the tool registry accept.
NAME_PATTERN: Final = re.compile(r"^[a-z][a-z_]{1,40}$")
# A slow step longer than this would only ever hit the run's own time limit.
MAX_DELAY_SECONDS: Final = 600.0


class AgentFaultKind(StrEnum):
    """What goes wrong in a run."""

    CRASH_AFTER_COMMIT = "crash_after_commit"
    CRASH_IN_NODE = "crash_in_node"
    SLOW_NODE = "slow_node"


class SimulatedCrash(BaseException):
    """The process acting as if it were killed at an injected fault.

    It derives from `BaseException` so that no `except Exception` handler records the run as
    failed: like a real crash, the run is left for recovery to find.
    """


@dataclass(frozen=True, slots=True)
class AgentFault:
    """One injected fault.

    Attributes:
        kind: What goes wrong.
        target: The tool (`crash_after_commit`; `None` for every tool) or the graph step.
        seconds: How long a slow step waits (`slow_node` only).
    """

    kind: AgentFaultKind
    target: str | None = None
    seconds: float | None = None


@dataclass(frozen=True, slots=True)
class AgentFaults:
    """The faults in place for a process; empty (and false) when there are none.

    Attributes:
        items: The faults, in the setting's order.
    """

    items: tuple[AgentFault, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.items)

    def crashes_after_commit(self, tool: str) -> bool:
        """Whether executing an action of `tool` crashes right after its commit."""
        return any(
            fault.kind is AgentFaultKind.CRASH_AFTER_COMMIT and fault.target in {None, tool}
            for fault in self.items
        )

    def crashes_in(self, node: str) -> bool:
        """Whether the run crashes when it reaches the graph step `node`."""
        return any(
            fault.kind is AgentFaultKind.CRASH_IN_NODE and fault.target == node
            for fault in self.items
        )

    def delay_in(self, node: str) -> float:
        """The seconds the graph step `node` waits before it runs; 0 for none."""
        for fault in self.items:
            if fault.kind is AgentFaultKind.SLOW_NODE and fault.target == node:
                return fault.seconds or 0.0
        return 0.0


NO_AGENT_FAULTS: Final = AgentFaults()


def parse_agent_faults(text: str | None) -> AgentFaults:
    """Read `AGENT_FAULTS`: items separated by `;` (see the module's docstring).

    Args:
        text: The setting; `None` or blank for no fault.

    Returns:
        The faults, in the setting's order.

    Raises:
        ValueError: If an item does not follow the format, or a step or tool is named twice for
            the same kind; the message quotes the item.
    """
    if text is None:
        return NO_AGENT_FAULTS
    faults: list[AgentFault] = []
    for item in (part.strip() for part in text.split(";")):
        if not item:
            continue
        fault = _fault(item)
        if any((seen.kind, seen.target) == (fault.kind, fault.target) for seen in faults):
            raise ValueError(f"The fault {item!r} is listed twice.")
        faults.append(fault)
    return AgentFaults(tuple(faults))


def _fault(item: str) -> AgentFault:
    kind_text, *rest = item.split(":")
    try:
        kind = AgentFaultKind(kind_text)
    except ValueError as exc:
        raise ValueError(
            f"The fault {item!r} is not crash_after_commit[:tool], crash_in_node:<node> or "
            "slow_node:<node>:<seconds>."
        ) from exc
    match kind:
        case AgentFaultKind.CRASH_AFTER_COMMIT:
            return _crash_after_commit(item, rest)
        case AgentFaultKind.CRASH_IN_NODE:
            return _crash_in_node(item, rest)
        case AgentFaultKind.SLOW_NODE:
            return _slow_node(item, rest)


def _crash_after_commit(item: str, rest: list[str]) -> AgentFault:
    if len(rest) > 1:
        raise ValueError(f"The fault {item!r} is not crash_after_commit[:tool].")
    tool = _name(item, rest[0]) if rest else None
    return AgentFault(AgentFaultKind.CRASH_AFTER_COMMIT, target=tool)


def _crash_in_node(item: str, rest: list[str]) -> AgentFault:
    if len(rest) != 1:
        raise ValueError(f"The fault {item!r} is not crash_in_node:<node>.")
    return AgentFault(AgentFaultKind.CRASH_IN_NODE, target=_name(item, rest[0]))


def _slow_node(item: str, rest: list[str]) -> AgentFault:
    if len(rest) != 2:  # noqa: PLR2004 - a step and a duration
        raise ValueError(f"The fault {item!r} is not slow_node:<node>:<seconds>.")
    node, seconds_text = rest
    try:
        seconds = float(seconds_text)
    except ValueError:
        seconds = math.nan
    if not 0 < seconds <= MAX_DELAY_SECONDS:
        raise ValueError(
            f"The fault {item!r} needs a number of seconds above 0 and at most "
            f"{MAX_DELAY_SECONDS:g}."
        )
    return AgentFault(AgentFaultKind.SLOW_NODE, target=_name(item, node), seconds=seconds)


def _name(item: str, name: str) -> str:
    if not NAME_PATTERN.fullmatch(name):
        raise ValueError(
            f"The fault {item!r} names {name!r}, which is not a step or tool name (lower-case "
            "letters and underscores)."
        )
    return name
