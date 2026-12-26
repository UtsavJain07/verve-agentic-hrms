"""An eval run's report: `summary.json`, `report.md` and `events.jsonl` in `<reports>/<run_id>/`.

The run id is `<UTC date>-<suite>-<split>-<mode>-<code_tree[:8]>`. The header says what was
measured and with what: the suite, split, dataset version and SHA-256, the items of each kind, the
mode, how many recordings came from the live models and how many from the fake provider, the
models that served, the thresholds and their source, the code tree and the anchor date.

A run that the fake provider answered, directly or through its recordings, measures nothing about
the models: its report says so on its first line, and its numbers are never quoted.
"""

import json
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Final

FAKE_NOTICE: Final = "Fake provider: checks the pipeline, measures nothing about the models"
REPORTS_DIR: Final = Path(__file__).resolve().parents[2] / "reports"
CODE_TREE_PREFIX: Final = 8


@dataclass(frozen=True, slots=True)
class RunHeader:
    """What a run measured, and with what.

    Attributes:
        suite: The suite, such as `rag`.
        split: `dev` or `test`.
        dataset_version: The dataset version.
        split_sha256: The split's SHA-256.
        items: The items of each kind.
        mode: `replay`, `fake`, `record` or `live`.
        day: The UTC day the run started.
        code_tree: The tree id of the evaluated files.
        anchor: The frozen clock's anchor date.
        sources: How many recordings came from each source (`live`, `fake`).
        models: The models that served, with how many calls each.
        thresholds: The abstention thresholds used, with their source.
        options: The run's switches, such as ablations or retrieval only.
    """

    suite: str
    split: str
    dataset_version: int
    split_sha256: str
    items: Mapping[str, int]
    mode: str
    day: date
    code_tree: str
    anchor: date
    sources: Mapping[str, int] = field(default_factory=dict)
    models: Sequence[Mapping[str, Any]] = ()
    thresholds: Mapping[str, Any] = field(default_factory=dict)
    options: Mapping[str, Any] = field(default_factory=dict)

    @property
    def run_id(self) -> str:
        """`<UTC date>-<suite>-<split>-<mode>-<code_tree[:8]>`."""
        prefix = self.code_tree[:CODE_TREE_PREFIX]
        return f"{self.day.isoformat()}-{self.suite}-{self.split}-{self.mode}-{prefix}"

    @property
    def fake(self) -> bool:
        """Whether the fake provider answered any of the run, directly or by its recordings."""
        return self.mode == "fake" or self.sources.get("fake", 0) > 0

    def as_dict(self) -> dict[str, Any]:
        """Return the header as JSON values."""
        return {
            "run_id": self.run_id,
            "suite": self.suite,
            "split": self.split,
            "dataset_version": self.dataset_version,
            "split_sha256": self.split_sha256,
            "items": dict(self.items),
            "mode": self.mode,
            "recording_sources": dict(self.sources),
            "models": [dict(model) for model in self.models],
            "thresholds": dict(self.thresholds),
            "code_tree": self.code_tree,
            "anchor": self.anchor.isoformat(),
            "options": dict(self.options),
        }


def write_report(
    header: RunHeader,
    summary: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    *,
    root: Path | None = None,
    sections: Sequence[str] = (),
) -> Path:
    """Write a run's report into `<root>/<run_id>/` and return that folder (see `report_root`).

    `sections` are Markdown a suite adds to `report.md` after the metrics, such as a table per
    kind of task or the failures with their events.
    """
    folder = report_root(header, root) / header.run_id
    folder.mkdir(parents=True, exist_ok=True)
    document: dict[str, Any] = {"header": header.as_dict(), "metrics": dict(summary)}
    if header.fake:
        document = {"notice": FAKE_NOTICE} | document
    (folder / "summary.json").write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (folder / "report.md").write_text(render_markdown(header, summary, sections), encoding="utf-8")
    (folder / "events.jsonl").write_text(
        "".join(
            json.dumps(event, sort_keys=True, ensure_ascii=False, default=str) + "\n"
            for event in events
        ),
        encoding="utf-8",
    )
    return folder


def report_root(header: RunHeader, chosen: Path | None) -> Path:
    """Return where a run's report goes: the folder chosen, else `evals/reports/`.

    With no folder chosen, the report of a run the fake provider answered goes to a new temporary
    folder instead, so that it stays out of the repository.
    """
    if chosen is not None:
        return chosen
    if header.fake:
        return Path(tempfile.mkdtemp(prefix=f"verve-eval-{header.run_id}-"))
    return REPORTS_DIR


def chosen_root(header: RunHeader, chosen: Path | None) -> Path:
    """Return where a run's report goes when a folder may be chosen (see `report_root`).

    A folder chosen inside `evals/reports/` is not used for a run the fake provider answered: its
    report goes to a new temporary folder instead, as it does when no folder is chosen.
    """
    if chosen is not None and header.fake and chosen.resolve().is_relative_to(REPORTS_DIR):
        return report_root(header, None)
    return report_root(header, chosen)


def render_markdown(
    header: RunHeader, summary: Mapping[str, Any], sections: Sequence[str] = ()
) -> str:
    """Return the report as Markdown: a fake run's notice, the header, the metrics, the sections."""
    lines: list[str] = []
    if header.fake:
        lines += [FAKE_NOTICE, ""]
    lines += [f"# Eval run {header.run_id}", "", "| | |", "|---|---|"]
    for name, value in header.as_dict().items():
        if name != "run_id":
            lines.append(f"| {name} | {_cell(value)} |")
    lines += ["", "## Metrics", ""]
    lines += _metric_lines(summary, depth=0)
    for section in sections:
        lines += ["", section.rstrip("\n")]
    return "\n".join(lines).rstrip("\n") + "\n"


def _metric_lines(values: Mapping[str, Any], depth: int) -> list[str]:
    lines: list[str] = []
    indent = "  " * depth
    for name, value in values.items():
        if isinstance(value, dict) and "value" in value and "n" in value:
            lines.append(f"{indent}- {name}: {_estimate(value)}")
        elif isinstance(value, dict):
            lines.append(f"{indent}- {name}:")
            lines += _metric_lines(value, depth + 1)
        elif isinstance(value, list):
            lines.append(f"{indent}- {name}: {len(value)}")
            lines += [f"{indent}  - {_cell(entry)}" for entry in value]
        else:
            lines.append(f"{indent}- {name}: {value}")
    return lines


def _estimate(value: Mapping[str, Any]) -> str:
    if value.get("value") is None:
        return f"n/a (n={value['n']})"
    low, high = value.get("low"), value.get("high")
    interval = "" if low is None or high is None else f" [{low:.3f}, {high:.3f}]"
    return f"{value['value']:.3f}{interval} (n={value['n']})"


def _cell(value: object) -> str:
    if isinstance(value, dict | list):
        return json.dumps(value, sort_keys=True, ensure_ascii=False).replace("|", "\\|")
    return str(value)
