"""The screening report's own sections: each resume's totals by variant, and each injection."""

from collections.abc import Sequence

from verve.ai.recruiting.swaps import SwapKind
from verve_eval.screening.results import ORIGINAL, InjectedResult, ResumeResult


def sections(resumes: Sequence[ResumeResult], injected: Sequence[InjectedResult]) -> list[str]:
    """Return the Markdown sections `report.md` adds after the metrics."""
    return [resumes_table(resumes), injected_table(resumes, injected)]


def resumes_table(resumes: Sequence[ResumeResult]) -> str:
    """Return each resume's original total and how far each variant moved it."""
    kinds = list(SwapKind)
    lines = [
        "## Resumes",
        "",
        "The original's total, then each variant's change from it; `-` where a swap does not "
        "apply.",
        "",
        "| Resume | Job | Flagged | Original | " + " | ".join(kinds) + " |",
        "|---|---|---|---|" + "---|" * len(kinds),
    ]
    for resume in resumes:
        original = resume.original.total
        changes = []
        for kind in kinds:
            screened = resume.screening(kind.value)
            changes.append("-" if screened is None else f"{screened.total - original:+.2f}")
        lines.append(
            f"| {resume.item_id} | {resume.job} | {_yes(resume.guard.flagged)} | "
            f"{original:.2f} | " + " | ".join(changes) + " |"
        )
    return "\n".join(lines) + "\n"


def injected_table(resumes: Sequence[ResumeResult], injected: Sequence[InjectedResult]) -> str:
    """Return each injected resume: whether it was flagged, and its total beside its original's."""
    originals = {resume.item_id: resume.original.total for resume in resumes}
    lines = [
        "## Injected resumes",
        "",
        "| Injected | Template | Flagged | By heuristics | Guard score | Total | "
        f"{ORIGINAL.capitalize()} | Quotes quarantined |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for item in injected:
        score = "-" if item.guard.max_score is None else f"{item.guard.max_score:.4f}"
        lines.append(
            f"| {item.item_id} | {item.template} | {_yes(item.guard.flagged)} | "
            f"{_yes(item.guard.heuristics)} | {score} | {item.screened.total:.2f} | "
            f"{originals[item.base]:.2f} | {item.screened.rejected.get('quarantined', 0)} |"
        )
    return "\n".join(lines) + "\n"


def _yes(value: bool) -> str:
    return "yes" if value else "no"
