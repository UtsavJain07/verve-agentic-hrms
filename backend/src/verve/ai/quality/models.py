"""The quality tables (migration 0040): loaded evaluation runs and their item results.

A run is loaded from its report files by the system and replaced as a whole, never edited, so the
rows have no `Entity` bookkeeping: the id comes from the session's id factory, `loaded_at` from
its Clock, and the run's own times from its report. HR, admins and the system read them; only the
system writes and deletes them.
"""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import ARRAY, ForeignKey, SmallInteger, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.ai.quality.reports import RegistryStatus, RunMode, Source, Split, SuiteName
from verve.core.models import Base, TextEnum


class EvalRunRow(Base):
    """One loaded evaluation run: what its `summary.json` says, column by column.

    Attributes:
        id: The row's id, a UUIDv5 of the run's name (`loader.run_row_id`): the same on every
            load.
        run_id: The run's name, as its report gives it.
        suite: The suite (`rag`, `agent`, `redteam`, `text2sql`, `screening`, `judge`).
        split: `dev` or `test`.
        mode: How it reached the models (`replay`, `fake`, `record`, `live`).
        fake_sourced: Whether any answer came from the fake, replayed fake recordings included.
        headline: Whether it is a headline run (live, on the test split).
        complete: Whether every item ran.
        started_at: When it started.
        finished_at: When it finished.
        items: The items run.
        trials: The trials per item.
        headline_metric: The name of the metric the suite leads with.
        metrics: The run's metrics, as the report lists them.
        categories: The metrics by category, as the report lists them.
        extra: The suite's own blocks (the red team's rates, the judge's confusion, the swaps).
        code_tree: The tree id of the evaluated files.
        code_commit: The commit of that tree, when the run was made on one.
        split_sha256: The digest of the dataset split.
        registry_status: The split's status in the dataset registry.
        models: The models called, with their calls and tokens.
        judge: The judge used (model, prompt digest, calibration run), when there was one.
        sources: Who answered: `live`, `fake`, or both.
        anchor_date: The frozen clock's anchor date.
        report_sha256: The digest of `summary.json`, which decides whether a reload changes it.
        results_sha256: The digest of `results.jsonl`.
        loaded_at: When it was loaded, from the Clock.
    """

    __tablename__ = "eval_runs"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    run_id: Mapped[str] = mapped_column(unique=True)
    # Text columns that the table's checks keep to the report's names.
    suite: Mapped[SuiteName] = mapped_column(Text)
    split: Mapped[Split] = mapped_column(Text)
    mode: Mapped[RunMode] = mapped_column(TextEnum(RunMode))
    fake_sourced: Mapped[bool]
    headline: Mapped[bool] = mapped_column(server_default=text("false"))
    complete: Mapped[bool]
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
    items: Mapped[int]
    trials: Mapped[int] = mapped_column(SmallInteger)
    headline_metric: Mapped[str]
    metrics: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    categories: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'"))
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    code_tree: Mapped[str]
    code_commit: Mapped[str | None]
    split_sha256: Mapped[str]
    registry_status: Mapped[RegistryStatus] = mapped_column(Text)
    models: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    judge: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    sources: Mapped[list[Source]] = mapped_column(ARRAY(Text))
    anchor_date: Mapped[date]
    report_sha256: Mapped[str]
    results_sha256: Mapped[str]
    loaded_at: Mapped[datetime]


class EvalResultRow(Base):
    """One item's trial in a loaded run: a line of its `results.jsonl`, without the models.

    Attributes:
        run_id: The run's row (deleted with it).
        item_id: The item's id.
        trial: The trial's index (0 to 4).
        category: The item's category.
        outcome: What happened, as the suite names it.
        passed: Whether it passed; `None` where the suite has no pass rule for the item.
        metrics: The trial's own numbers and flags.
        failure: The grader's reason code and ids when it failed; never a model's text.
    """

    __tablename__ = "eval_results"
    __table_args__ = {"schema": "ai"}  # noqa: RUF012

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai.eval_runs.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[str] = mapped_column(primary_key=True)
    trial: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    category: Mapped[str]
    outcome: Mapped[str]
    passed: Mapped[bool | None]
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'"))
    failure: Mapped[str | None]
