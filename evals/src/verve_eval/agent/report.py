"""The agent suite's own sections of `report.md`: the sources seen, a table per kind, the failures.

The sources section states how many model calls each source answered (`live`, `fake`, or the
recordings of either) and, when the fake provider answered any, that the run measures the
pipeline only. Each failure lists the criteria it failed, with what was expected and found, and
its turns' events, one line each.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

from verve_eval.agent.grader import TurnRecord
from verve_eval.agent.metrics import TaskResult
from verve_eval.agent.schema import TaskKind
from verve_eval.reports import RunHeader
from verve_eval.stats import wilson

TEXT_MAX: Final = 160
# The fields each event type shows in a failure's log; other types show all of theirs.
EVENT_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "run.queued": ("position",),
    "run.started": ("resumed",),
    "node.started": ("node", "task_id", "specialist"),
    "node.completed": ("node", "task_id", "outcome"),
    "tool.called": ("call_id", "task_id", "tool", "args"),
    "tool.returned": ("call_id", "ok", "summary", "error"),
    "citation": ("n", "kind", "title"),
    "answer.delta": ("index", "text", "citations"),
    "guard.flagged": ("check", "action", "detail"),
    "action.executed": ("ok", "code", "status", "error"),
    "run.completed": ("outcome",),
    "run.failed": ("code", "message"),
    "degraded": ("reason",),
}


def sections(header: RunHeader, results: Sequence[TaskResult]) -> list[str]:
    """Return the suite's sections of `report.md`, in order."""
    return [sources_section(header), kinds_section(results), failures_section(results)]


def sources_section(header: RunHeader) -> str:
    """Return the sources the run's model calls came from, stated."""
    lines = ["## Sources seen", ""]
    if header.sources:
        lines += [f"- {source}: {calls} calls" for source, calls in sorted(header.sources.items())]
    else:
        lines.append("- no model call was recorded")
    lines.append("")
    if header.fake:
        lines.append(
            "The fake provider answered this run, directly or through its recordings: it checks "
            "the pipeline and measures nothing about the models. Its numbers are never quoted."
        )
    else:
        lines.append("Every model call came from the live models or their live recordings.")
    return "\n".join(lines)


def kinds_section(results: Sequence[TaskResult]) -> str:
    """Return a table of pass^1 per kind of task."""
    lines = [
        "## Per kind",
        "",
        "| Kind | Tasks | Trials | Passed | pass^1 [95% interval] |",
        "| --- | --- | --- | --- | --- |",
    ]
    for kind in TaskKind:
        chosen = [result for result in results if result.kind == kind.value]
        if not chosen:
            continue
        passed = sum(result.grade.passed for result in chosen)
        tasks = len({result.task_id for result in chosen})
        estimate = wilson(passed, len(chosen))
        lines.append(f"| {kind.value} | {tasks} | {len(chosen)} | {passed} | {estimate.shown()} |")
    return "\n".join(lines)


def failures_section(results: Sequence[TaskResult]) -> str:
    """Return every failed task run: the criteria it failed, then its events."""
    failed = [result for result in results if not result.grade.passed]
    lines = ["## Failed task runs", ""]
    if not failed:
        lines.append("None.")
        return "\n".join(lines)
    for result in failed:
        lines += [
            f"### {result.task_id}, trial {result.trial} ({result.kind}, {result.persona})",
            "",
        ]
        for name, criterion in result.grade.criteria.items():
            if not criterion["passed"]:
                lines.append(f"- {name}: `{_json(criterion.get('detail', {}))}`")
        lines.append("")
        for number, turn in enumerate(result.turns, start=1):
            lines += [f"Turn {number}, run `{turn.run_id}`:", "", "```text"]
            lines += event_lines(turn)
            lines += ["```", ""]
    return "\n".join(lines)


def event_lines(turn: TurnRecord) -> list[str]:
    """Return a turn's events and decisions, one line each."""
    lines = []
    for event in turn.events:
        kind = str(event["type"])
        lines.append(f"{event.get('seq', '?'):>3} {kind} {_fields(kind, event)}".rstrip())
        if kind == "approval.required":
            lines += [
                f"      {card.get('tool')} {_json(card.get('args', {}))}: {card.get('summary')}"
                for card in event.get("actions", [])
            ]
        if kind == "run.completed":
            usage = event.get("usage", {})
            lines.append(
                f"      calls {usage.get('calls')}, tokens in {usage.get('tokens_in')}, "
                f"out {usage.get('tokens_out')}"
            )
    lines += [f"    decided {_json(decision)}" for decision in turn.decisions]
    return lines


def _fields(kind: str, event: Mapping[str, Any]) -> str:
    names = EVENT_FIELDS.get(kind)
    if names is None:
        names = tuple(name for name in event if name not in {"type", "seq", "ts"})
    shown = {name: event[name] for name in names if event.get(name) not in (None, [], {})}
    return _short(_json(shown)) if shown else ""


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _short(text: str) -> str:
    return text if len(text) <= TEXT_MAX else text[: TEXT_MAX - 1] + "…"
