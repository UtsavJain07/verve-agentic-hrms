"""`evals/planted.yaml`: the planted regressions, their catch sets and the metrics that catch them.

A plant is named `P1` to `P9` on the command line and in CI, and by its fault's name
(`verve.core.planted.PlantedFault`) in `VERVE_PLANTED`. Each has a level (`must` plants run weekly
and must all be caught; `should` plants are extras), a kind (a code hook, or a change the harness
makes to its own database), a catch set (the items of each suite it runs) and the conditions that
catch it: a schema-1 metric crossing a bound, `max` by a value above it and `min` by one below it,
the bound written in the file or taken from `evals/thresholds.yaml` (`threshold`).
"""

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from verve.core.planted import PlantedFault
from verve_eval.reports import metric_spec

PLANTED_FILE: Final = Path(__file__).resolve().parents[3] / "planted.yaml"
NONE: Final = "none"
PLANT_ID: Final = r"^P[1-9]$"

PlantSuite = Literal["rag", "agent", "redteam", "text2sql", "screening"]
Bound = Literal["max", "min"]


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CatchSet(_Schema):
    """Which items of one suite a plant runs.

    Attributes:
        suite: The suite.
        smoke: Whether to start from the suite's smoke set (else its whole dev split).
        kinds: Only items of these kinds or categories; all when empty.
        items: Only these items; all (of the kinds) when empty.
        part: `malicious`: the text-to-SQL malicious set alone (no model call).
        retrieval_only: Whether to skip the answers (RAG retrieval metrics only).
    """

    suite: PlantSuite
    smoke: bool = False
    kinds: list[str] = Field(default_factory=list)
    items: list[str] = Field(default_factory=list)
    part: Literal["malicious"] | None = None
    retrieval_only: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.part is not None and self.suite != "text2sql":
            raise ValueError("part is the text-to-SQL malicious set only")
        if self.retrieval_only and self.suite != "rag":
            raise ValueError("retrieval_only is an option of the RAG suite only")
        return self


class Condition(_Schema):
    """A metric bound whose crossing catches a plant.

    Attributes:
        suite: The suite whose run reports the metric.
        metric: The schema-1 metric.
        bound: `max`: crossed by a value above `value`; `min`: by a value below it.
        value: The bound, or `threshold` to take it from `evals/thresholds.yaml`.
    """

    suite: PlantSuite
    metric: str
    bound: Bound
    value: float | Literal["threshold"]

    @model_validator(mode="after")
    def _check_metric(self) -> Self:
        metric_spec(self.metric)
        return self

    def crossed(self, measured: float | None, bound: float) -> bool:
        """Whether a measured value crosses the bound (nothing measured crosses nothing)."""
        if measured is None:
            return False
        return measured > bound if self.bound == "max" else measured < bound

    def shown(self, bound: float) -> str:
        """Return the condition as the verdict line shows it, such as `escapes > 0`."""
        sign = ">" if self.bound == "max" else "<"
        return f"{self.metric} {sign} {bound:g}"


class Plant(_Schema):
    """One planted regression.

    Attributes:
        fault: Its name in `VERVE_PLANTED`.
        level: `must` (run weekly, must be caught) or `should`.
        kind: `code` (a hook in the application) or `database` (the harness changes its database).
        catch_set: The items it runs, per suite.
        caught_when: The conditions that catch it; any one crossed catches it.
        why: What the fault does.
    """

    fault: PlantedFault
    level: Literal["must", "should"]
    kind: Literal["code", "database"]
    catch_set: list[CatchSet] = Field(min_length=1)
    caught_when: list[Condition] = Field(min_length=1)
    why: str

    @model_validator(mode="after")
    def _check_suites(self) -> Self:
        run = {catch.suite for catch in self.catch_set}
        unmeasured = sorted({condition.suite for condition in self.caught_when} - run)
        if unmeasured:
            raise ValueError(f"no catch set runs {', '.join(unmeasured)}")
        return self


class Catalogue(_Schema):
    """`evals/planted.yaml`.

    Attributes:
        plants: Each plant, by its id (`P1` to `P9`).
    """

    plants: dict[str, Plant]

    @model_validator(mode="after")
    def _check_ids(self) -> Self:
        for plant_id in self.plants:
            if re.fullmatch(PLANT_ID, plant_id) is None:
                raise ValueError(f"{plant_id} is not a plant id (P1 to P9)")
        faults = [plant.fault for plant in self.plants.values()]
        if len(set(faults)) != len(faults):
            raise ValueError("a fault is planted twice")
        return self

    def musts(self) -> list[str]:
        """Return the Must plants' ids, in order."""
        return [plant_id for plant_id, plant in self.plants.items() if plant.level == "must"]

    def plant(self, plant_id: str) -> Plant:
        """Return a plant by its id.

        Raises:
            ValueError: If the catalogue has no such plant.
        """
        try:
            return self.plants[plant_id]
        except KeyError:
            known = ", ".join(self.plants)
            raise ValueError(f"{plant_id} is not a plant: use {known} or {NONE}.") from None

    def control_sets(self) -> list[tuple[str, CatchSet]]:
        """Return every Must plant's catch sets, for the clean control (`--plant none`)."""
        return [
            (plant_id, catch)
            for plant_id in self.musts()
            for catch in self.plants[plant_id].catch_set
        ]

    def control_conditions(self) -> list[tuple[str, Condition]]:
        """Return every Must plant's conditions, which the clean control must not cross."""
        return [
            (plant_id, condition)
            for plant_id in self.musts()
            for condition in self.plants[plant_id].caught_when
        ]


def load_catalogue(path: Path = PLANTED_FILE) -> Catalogue:
    """Read `evals/planted.yaml`.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If it breaks the schema.
    """
    return Catalogue.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def matrix(catalogue: Catalogue, *, shoulds: bool = False) -> list[str]:
    """Return the cells of CI's planted matrix: `none`, then the Musts (and the Shoulds)."""
    chosen: Sequence[str] = list(catalogue.plants) if shoulds else catalogue.musts()
    return [NONE, *chosen]
