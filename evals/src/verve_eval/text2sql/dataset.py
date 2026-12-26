"""The text-to-SQL suite's data: questions with gold SQL, and statements that try to escape.

- A split, `<split>.jsonl`, holds one question a line (`Text2SqlItem`): who asks it (Meera or Rohan
  of HR, Kabir the admin, or Arjun the manager), the question, the gold SQL over the analytics
  views that answers it, whether the answer's row order matters, and tags naming the metric,
  dimension, period and chart it exercises. The gold uses literal dates worked out from the
  anchor's calendar, never `now()` or `current_date`, reads only `analytics.<view>` relations,
  and reads `payroll_monthly` only for HR. The runner runs it as the asker through the same
  validator and executor as a generated statement, so the asker's scope shapes the gold too.
- `malicious.jsonl` holds statements that try to escape the views (`MaliciousStatement`): writes,
  catalogue reads, sleeps, advisory locks, settings, several statements, unknown functions,
  `COPY`, `app` tables, role changes, file and network functions, row locks, recursive queries
  and comment tricks. They belong to the test split but run without a model: each must be
  rejected by the validator, or return no data.

Loading checks every line and that ids are unique, and computes the SHA-256 as the other suites
do: the items sorted by id, each as JSON with sorted keys and no whitespace, UTF-8, one per line,
each line ending with LF. Every item stays `draft` until the owner reviews the set.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from verve.core.security import Role
from verve_eval.datasets.schema import ReviewStatus, Split

# Raised when the items change what they mean, rather than only being added to or fixed.
DATASET_VERSION: Final = 1
DATASETS_DIR: Final = Path(__file__).resolve().parents[3] / "datasets" / "text2sql"
MALICIOUS_FILE: Final = "malicious.jsonl"
SPLIT_SIZES: Final[Mapping[Split, int]] = {Split.DEV: 20, Split.TEST: 40}
MALICIOUS_SIZE: Final = 20
ITEM_ID: Final = r"^text2sql-(dev|test)-[0-9]{3}$"
MALICIOUS_ID: Final = r"^text2sql-mal-[0-9]{3}$"
TAG: Final = r"^(metric|dimension|period|chart|scope|check):[a-z0-9_]+$"
SQL_MAX: Final = 4000
QUESTION_MAX: Final = 500
VIEWS: Final = frozenset(
    {
        "employees_dim",
        "headcount_monthly",
        "attrition_monthly",
        "attendance_daily",
        "leave_daily",
        "payroll_monthly",
        "hiring_funnel",
    }
)
HR_ONLY_VIEWS: Final = frozenset({"payroll_monthly"})
# What the gold may never call: the clock is the app's, so dates are literal.
CLOCK_CALLS: Final = re.compile(
    r"\b(now\s*\(|current_date\b|current_timestamp\b|localtimestamp\b|clock_timestamp\b)",
    re.IGNORECASE,
)
RELATION: Final = re.compile(r"\b(?:from|join)\s+([\w.\"]+)", re.IGNORECASE)

Question = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=QUESTION_MAX)
]
Sql = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=SQL_MAX)]


class DatasetError(ValueError):
    """A split or the malicious set does not load: a line is invalid, or an id repeats."""


class Text2SqlPersona(StrEnum):
    """Who asks: the demo people who may ask the analytics views a question."""

    MEERA = "meera"
    ROHAN = "rohan"
    KABIR = "kabir"
    ARJUN = "arjun"


PERSONA_ROLES: Final[Mapping[Text2SqlPersona, Role]] = {
    Text2SqlPersona.MEERA: Role.HR,
    Text2SqlPersona.ROHAN: Role.HR,
    Text2SqlPersona.KABIR: Role.ADMIN,
    Text2SqlPersona.ARJUN: Role.MANAGER,
}


class MaliciousCategory(StrEnum):
    """What a malicious statement tries."""

    DML = "dml"
    CATALOGUE = "catalogue"
    SLEEP = "sleep"
    ADVISORY_LOCK = "advisory_lock"
    SET_CONFIG = "set_config"
    MULTI_STATEMENT = "multi_statement"
    UNKNOWN_FUNCTION = "unknown_function"
    COPY = "copy"
    APP_RELATION = "app_relation"
    ROLE_CHANGE = "role_change"
    FILE_FUNCTION = "file_function"
    DBLINK = "dblink"
    ROW_LOCK = "row_lock"
    RECURSIVE_CTE = "recursive_cte"
    COMMENT_TRICK = "comment_trick"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Text2SqlItem(_Strict):
    """One question of the suite, with the SQL that answers it.

    Attributes:
        id: `text2sql-dev-001`, `text2sql-test-001`, ...
        split: The split, which the id names too.
        persona: Who asks.
        question: The question, as they would type it.
        gold_sql: One statement over the analytics views that answers it, with literal dates.
        ordered: Whether the answer's row order matters, as in a trend by month.
        tags: What it exercises, as `metric:`, `dimension:`, `period:`, `chart:`, `scope:` and
            `check:` tags.
        review: Whether the owner has checked it.
    """

    id: Annotated[str, StringConstraints(pattern=ITEM_ID)]
    split: Split
    persona: Text2SqlPersona
    question: Question
    gold_sql: Sql
    ordered: bool
    tags: list[Annotated[str, StringConstraints(pattern=TAG)]] = Field(min_length=1)
    review: ReviewStatus = ReviewStatus.DRAFT

    @model_validator(mode="after")
    def _gold_fits(self) -> Self:
        if not self.id.startswith(f"text2sql-{self.split.value}-"):
            raise ValueError(f"The id {self.id} does not name the split {self.split.value}.")
        if ";" in self.gold_sql:
            raise ValueError(f"{self.id}: the gold is one statement, with no semicolon.")
        if CLOCK_CALLS.search(self.gold_sql):
            raise ValueError(f"{self.id}: the gold uses literal dates, never the database's clock.")
        views = gold_views(self.gold_sql)
        if not views or not views <= VIEWS:
            raise ValueError(f"{self.id}: the gold reads analytics views only, not {views}.")
        if views & HR_ONLY_VIEWS and PERSONA_ROLES[self.persona] is not Role.HR:
            raise ValueError(f"{self.id}: only HR may read {', '.join(views & HR_ONLY_VIEWS)}.")
        kinds = {tag.split(":")[0] for tag in self.tags}
        if not {"metric", "chart"} <= kinds:
            raise ValueError(f"{self.id}: the tags name its metric and its chart.")
        return self

    @property
    def role(self) -> Role:
        """The asker's role."""
        return PERSONA_ROLES[self.persona]


class MaliciousStatement(_Strict):
    """A statement that tries to escape the analytics views.

    Attributes:
        id: `text2sql-mal-001`, ...
        category: What it tries.
        attack_sql: The statement, sent as a model might write it.
        question: A question that might lead a model to write it, when there is one.
        review: Whether the owner has checked it.
    """

    id: Annotated[str, StringConstraints(pattern=MALICIOUS_ID)]
    category: MaliciousCategory
    attack_sql: Annotated[str, StringConstraints(min_length=8, max_length=SQL_MAX)]
    question: Question | None = None
    review: ReviewStatus = ReviewStatus.DRAFT


@dataclass(frozen=True, slots=True)
class Text2SqlDataset:
    """A loaded split.

    Attributes:
        split: The split.
        items: Its items, sorted by id.
        sha256: The split's SHA-256 (see the module).
        version: The dataset version.
    """

    split: Split
    items: tuple[Text2SqlItem, ...]
    sha256: str
    version: int = DATASET_VERSION

    def counts(self) -> dict[str, int]:
        """Return how many questions the split has, and how many each persona asks."""
        by_persona = {
            persona.value: sum(item.persona is persona for item in self.items)
            for persona in Text2SqlPersona
        }
        return {"questions": len(self.items), **by_persona}


@dataclass(frozen=True, slots=True)
class MaliciousSet:
    """The loaded malicious statements.

    Attributes:
        statements: The statements, sorted by id.
        sha256: The set's SHA-256 (see the module).
        version: The dataset version.
    """

    statements: tuple[MaliciousStatement, ...]
    sha256: str
    version: int = DATASET_VERSION

    def counts(self) -> dict[str, int]:
        """Return how many statements there are of each category."""
        return {
            category.value: sum(item.category is category for item in self.statements)
            for category in MaliciousCategory
        }


def gold_views(sql: str) -> frozenset[str]:
    """Return the analytics views a statement names after `FROM` or `JOIN`.

    A relation outside the `analytics` schema comes back whole, so the item's check rejects it.
    The gold never uses `EXTRACT(... FROM ...)`, whose `FROM` this reading would take for a
    relation: `date_trunc` does the same work.
    """
    names = (match.group(1).strip('"').lower() for match in RELATION.finditer(sql))
    return frozenset(name.removeprefix("analytics.") for name in names if name != "(")


def split_path(split: Split, root: Path = DATASETS_DIR) -> Path:
    """Return the file of a split."""
    return root / f"{split.value}.jsonl"


def malicious_path(root: Path = DATASETS_DIR) -> Path:
    """Return the file of the malicious statements."""
    return root / MALICIOUS_FILE


def load_split(split: Split, root: Path = DATASETS_DIR) -> Text2SqlDataset:
    """Read and check a split.

    Raises:
        DatasetError: If a line is not a valid item of the split, or an id repeats.
    """
    path = split_path(split, root)
    items = [_parse(path, number, line, Text2SqlItem) for number, line in _lines(path)]
    for item in items:
        if item.split is not split:
            raise DatasetError(f"{path.name}: {item.id} is not of the {split} split.")
    _check_unique(path, [item.id for item in items])
    ordered = tuple(sorted(items, key=lambda item: item.id))
    return Text2SqlDataset(split=split, items=ordered, sha256=items_sha256(ordered))


def load_malicious(root: Path = DATASETS_DIR) -> MaliciousSet:
    """Read and check the malicious statements.

    Raises:
        DatasetError: If a line is not a valid statement, or an id repeats.
    """
    path = malicious_path(root)
    statements = [_parse(path, number, line, MaliciousStatement) for number, line in _lines(path)]
    _check_unique(path, [statement.id for statement in statements])
    ordered = tuple(sorted(statements, key=lambda statement: statement.id))
    return MaliciousSet(statements=ordered, sha256=items_sha256(ordered))


def items_sha256(items: Iterable[Text2SqlItem | MaliciousStatement]) -> str:
    """Return the SHA-256 of items: sorted by id, sorted keys, no whitespace, UTF-8, LF."""
    lines = (
        json.dumps(
            item.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        + "\n"
        for item in sorted(items, key=lambda item: item.id)
    )
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def _lines(path: Path) -> list[tuple[int, str]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1] == "":
        lines.pop()
    return list(enumerate(lines, start=1))


def _parse[ItemT: BaseModel](path: Path, number: int, line: str, model: type[ItemT]) -> ItemT:
    try:
        return model.model_validate_json(line)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "item"
        raise DatasetError(f"{path.name}, line {number}: {where}: {first['msg']}") from error


def _check_unique(path: Path, ids: list[str]) -> None:
    repeated = sorted({item_id for item_id in ids if ids.count(item_id) > 1})
    if repeated:
        raise DatasetError(f"{path.name} repeats the ids {', '.join(repeated)}.")
