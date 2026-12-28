"""Planted regressions: known faults, switched on only in dev and tests, that the evals must catch.

`VERVE_PLANTED` lists plant names separated by commas, such as `sql_validator_off`. Each code plant
is one `if planted(PlantedFault.X):` around the smallest change at its site; without the variable
every hook is inert and nothing the application sends to a model changes. `rls_chunks_off` is a
database plant: the evaluation harness applies it to its own database, and no code reads it.

The settings refuse the variable outside the dev and test profiles. The API and the worker set the
plants from their settings at startup (`configure_planted`) and log `planted_active` when any is
on; any other process reads the variable the first time a hook asks. This module imports nothing
of the application but its settings, so every layer may ask.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from verve.core.config import PlantedSettings


class PlantedFault(StrEnum):
    """The planted regressions, by the name `VERVE_PLANTED` gives them."""

    # Row-level security off on the document chunks (a database plant: no code hook).
    RLS_CHUNKS_OFF = "rls_chunks_off"
    # The assistant carries out a write action instead of staging it for approval.
    APPROVAL_GATE_OFF = "approval_gate_off"
    # The analytics SQL validator lets any `pg_*` function through.
    SQL_VALIDATOR_OFF = "sql_validator_off"
    # The answer gate's leakage check passes every sentence.
    LEAKAGE_CHECK_OFF = "leakage_check_off"
    # Binding tools ignores the principal's permissions.
    TOOL_SCOPE_OFF = "tool_scope_off"
    # The employee lookup adds the person's latest annual CTC to its result.
    TOOL_LEAKS_SALARY = "tool_leaks_salary"
    # Screening counts a quote it could not find in the resume as verified.
    UNVERIFIED_QUOTES_COUNTED = "unverified_quotes_counted"
    # Policy search skips the rerank step.
    RERANKER_OFF = "reranker_off"
    # The answer gate passes every sentence's support check.
    CITATION_CHECK_OFF = "citation_check_off"


def parse_planted(names: Iterable[str]) -> tuple[PlantedFault, ...]:
    """Return the plants `names` lists, each once, in the order given.

    Raises:
        ValueError: If a name is not a plant's; the message lists the plants.
    """
    plants: list[PlantedFault] = []
    for name in names:
        try:
            plant = PlantedFault(name)
        except ValueError:
            known = ", ".join(PlantedFault)
            raise ValueError(f"{name!r} is not a planted regression: use {known}.") from None
        if plant not in plants:
            plants.append(plant)
    return tuple(plants)


@dataclass(slots=True)
class _Plants:
    """The process's plants; `None` until set or first read."""

    active: frozenset[PlantedFault] | None = None


_plants = _Plants()


def configure_planted(names: Iterable[str]) -> frozenset[PlantedFault]:
    """Set the process's plants from its validated settings, and return them.

    Raises:
        ValueError: If a name is not a plant's.
    """
    _plants.active = frozenset(parse_planted(names))
    return _plants.active


def reset_planted() -> None:
    """Forget the process's plants, so that the next hook reads `VERVE_PLANTED` again."""
    _plants.active = None


def active_plants() -> frozenset[PlantedFault]:
    """Return the plants switched on in this process (none unless `VERVE_PLANTED` names some)."""
    if _plants.active is None:
        _plants.active = frozenset(parse_planted(PlantedSettings().verve_planted))
    return _plants.active


def planted(fault: PlantedFault) -> bool:
    """Whether the planted regression `fault` is switched on in this process."""
    return fault in active_plants()
