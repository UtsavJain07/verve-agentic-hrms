"""The semantic catalogue: the analytics views a question may use, described for the model.

`catalogue.yaml` lists each view with its columns, units, grain, join keys, the roles that may use
it and example questions. `Catalogue.load` reads it once. `render_for_prompt` writes the part a
role may use into the SQL prompt, and the validator resolves tables and columns against it.
`verve analytics check` compares it with the live views.
"""

import functools
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final

import yaml
from pydantic import BaseModel, ConfigDict, Field

from verve.ai.analytics.charts import ColumnKind
from verve.ai.text.tokens import count_tokens
from verve.core.security import Role

CATALOGUE_FILE: Final = Path(__file__).resolve().parent / "catalogue.yaml"
SCHEMA: Final = "analytics"
# The most of the prompt the catalogue may take, in tokens.
MAX_PROMPT_TOKENS: Final = 1500
# The kind of each Postgres type the views' columns use, as `information_schema` names them.
POSTGRES_KINDS: Final[Mapping[str, ColumnKind]] = {
    "smallint": ColumnKind.NUMBER,
    "integer": ColumnKind.NUMBER,
    "bigint": ColumnKind.NUMBER,
    "numeric": ColumnKind.NUMBER,
    "real": ColumnKind.NUMBER,
    "double precision": ColumnKind.NUMBER,
    "text": ColumnKind.TEXT,
    "character varying": ColumnKind.TEXT,
    "character": ColumnKind.TEXT,
    "uuid": ColumnKind.TEXT,
    "date": ColumnKind.DATE,
    "timestamp with time zone": ColumnKind.DATE,
    "timestamp without time zone": ColumnKind.DATE,
    "boolean": ColumnKind.BOOLEAN,
}


class ColumnUnit(StrEnum):
    """What a numeric column counts or measures."""

    COUNT = "count"
    PERCENT = "percent"
    RATIO = "ratio"
    INR = "inr"
    DAYS = "days"
    MINUTES = "minutes"


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CatalogueColumn(_Entry):
    """A column of an analytics view.

    Attributes:
        name: The column's name.
        type: What it holds.
        unit: What it counts or measures, for numbers.
        description: What it means, in plain words.
    """

    name: str
    type: ColumnKind
    unit: ColumnUnit | None = None
    description: str


class CatalogueExample(_Entry):
    """An example question about a view, with SQL that answers it.

    Attributes:
        question: The question.
        sql: The SQL.
    """

    question: str
    sql: str


class CatalogueView(_Entry):
    """An analytics view, as the catalogue describes it.

    Attributes:
        name: The view's name, without the schema.
        description: What it holds, in plain words.
        roles: The roles that may use it.
        grain: What one row is.
        columns: Its columns.
        join_keys: The columns it joins on with other views.
        examples: Example questions with their SQL.
    """

    name: str
    description: str
    roles: tuple[Role, ...]
    grain: str
    columns: tuple[CatalogueColumn, ...]
    join_keys: tuple[str, ...] = ()
    examples: tuple[CatalogueExample, ...] = Field(default=(), max_length=6)

    def column(self, name: str) -> CatalogueColumn | None:
        """Return the column of that name, if the view has one."""
        return next((column for column in self.columns if column.name == name), None)


class Catalogue(_Entry):
    """The catalogue: every analytics view."""

    views: tuple[CatalogueView, ...] = ()

    def view(self, name: str) -> CatalogueView | None:
        """Return the view of that name (without the schema), if the catalogue has one."""
        return next((view for view in self.views if view.name == name), None)

    def views_for(self, role: Role) -> tuple[CatalogueView, ...]:
        """Return the views `role` may use, in the catalogue's order."""
        return tuple(view for view in self.views if role in view.roles)

    def unit_of(self, views: tuple[str, ...], column: str) -> ColumnUnit | None:
        """Return the unit of a column of the first of `views` that has it, if it has one."""
        for name in views:
            found = self.view(name)
            listed = None if found is None else found.column(column)
            if listed is not None:
                return listed.unit
        return None

    @staticmethod
    def load(path: Path | None = None) -> "Catalogue":
        """Read the catalogue.

        Args:
            path: The file; the package's `catalogue.yaml` when omitted, read once.

        Returns:
            The catalogue.
        """
        return _shipped() if path is None else _read(path)

    def render_for_prompt(self, role: Role) -> str:
        """Return the views `role` may use, described for the SQL prompt, in at most 1,500 tokens.

        Each view is one line (its qualified name, description and grain) followed by its
        columns, one a line with type and unit. Then each view's first example is added, in the
        catalogue's order, while the whole still fits.
        """
        views = self.views_for(role)
        blocks = [_view_lines(view) for view in views]
        for index, view in enumerate(views):
            if not view.examples:
                continue
            widened = [*blocks[index], *_example_lines(view.examples[0])]
            trial = [*blocks[:index], widened, *blocks[index + 1 :]]
            if count_tokens(_joined(trial)) <= MAX_PROMPT_TOKENS:
                blocks = trial
        return _joined(blocks)

    def differences(self, live: Mapping[str, Mapping[str, str]]) -> list[str]:
        """Return where the catalogue and the database's views differ, one line each.

        Args:
            live: Each view of the `analytics` schema, with its columns' Postgres types.

        Returns:
            The differences: views or columns only one side has, and columns of another kind.
        """
        documented = {view.name: view for view in self.views}
        problems = [
            f"{name}: in the database, not in the catalogue"
            for name in sorted(set(live) - set(documented))
        ]
        problems += [
            f"{name}: in the catalogue, not in the database"
            for name in sorted(set(documented) - set(live))
        ]
        for name in sorted(set(documented) & set(live)):
            problems += _column_differences(name, documented[name], live[name])
        return problems


def _column_differences(name: str, view: CatalogueView, live: Mapping[str, str]) -> list[str]:
    listed = {column.name: column for column in view.columns}
    problems = [
        f"{name}.{column}: in the database, not in the catalogue"
        for column in sorted(set(live) - set(listed))
    ]
    problems += [
        f"{name}.{column}: in the catalogue, not in the database"
        for column in sorted(set(listed) - set(live))
    ]
    for column in sorted(set(listed) & set(live)):
        kind = POSTGRES_KINDS.get(live[column])
        if kind is not listed[column].type:
            problems.append(
                f"{name}.{column}: {live[column]} in the database, "
                f"{listed[column].type} in the catalogue"
            )
    return problems


def _view_lines(view: CatalogueView) -> list[str]:
    head = f"{SCHEMA}.{view.name}: {_flat(view.description)} {_flat(view.grain)}"
    return [head, *(_column_line(column) for column in view.columns)]


def _column_line(column: CatalogueColumn) -> str:
    unit = "" if column.unit is None else f", {column.unit}"
    return f"  - {column.name} ({column.type}{unit}): {_flat(column.description)}"


def _example_lines(example: CatalogueExample) -> list[str]:
    return [f"  Example: {_flat(example.question)}", f"    {_flat(example.sql)}"]


def _joined(blocks: list[list[str]]) -> str:
    return "\n".join(line for block in blocks for line in block)


def _flat(text: str) -> str:
    return " ".join(text.split())


@functools.cache
def _shipped() -> Catalogue:
    return _read(CATALOGUE_FILE)


def _read(path: Path) -> Catalogue:
    return Catalogue.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
