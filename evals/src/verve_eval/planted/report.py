"""What a planted run writes into `--out`: `planted.json`, `planted.md` and `ci-summary.md`.

`ci-summary.md` gives the verdict, then one line per condition (the metric against its bound),
then the calls no recording answered. `planted.json` holds the same as JSON values, with each
suite's report folder; `planted.md` adds what the plant does.
"""

import json
from pathlib import Path
from typing import Any

from verve_eval.planted.harness import PLANTED_JSON, PLANTED_MD, PlantedResult
from verve_eval.smoke import ci_summary, write_ci_summary


def title(result: PlantedResult) -> str:
    """Return the run's title, such as `Planted P3 (sql_validator_off)`."""
    if result.fault is None:
        return "Planted none (the clean control)"
    return f"Planted {result.plant} ({result.fault})"


def planted_document(result: PlantedResult) -> dict[str, Any]:
    """Return the run as JSON values."""
    return {
        "plant": result.plant,
        "fault": result.fault,
        "verdict": result.verdict.value,
        "passed": result.passed,
        "conditions": [
            {
                "plant": item.plant,
                "suite": item.condition.suite,
                "metric": item.condition.metric,
                "bound": item.condition.bound,
                "value": item.bound,
                "measured": item.measured,
                "crossed": item.crossed,
            }
            for item in result.conditions
        ],
        "misses": [
            {"suite": miss.suite, "item": miss.item, "prompt": miss.prompt}
            for miss in result.misses
        ],
        "reports": [folder.name for folder in result.reports],
    }


def planted_markdown(result: PlantedResult, why: str | None = None) -> str:
    """Return `planted.md`: the verdict, what the plant does, the conditions, misses and reports."""
    lines = [f"# {title(result)}: {result.verdict.value}", ""]
    if why:
        lines += [why, ""]
    lines += ["## Conditions", "", *[f"- {item.line}" for item in result.conditions], ""]
    lines += ["## Not recorded (the fake answered)", ""]
    lines += [f"- {miss.line}" for miss in result.misses] or ["None."]
    lines += ["", "## Reports", "", *[f"- `{folder.name}`" for folder in result.reports]]
    return "\n".join(lines) + "\n"


def planted_summary(result: PlantedResult) -> str:
    """Return `ci-summary.md`: the verdict, each condition against its bound, then the misses."""
    shown = [f"{result.verdict.value}: {item.line}" for item in result.conditions]
    return ci_summary(
        title(result),
        failed=not result.passed,
        failures=shown,
        misses=[miss.line for miss in result.misses],
    )


def write_planted(result: PlantedResult, out: Path, why: str | None = None) -> Path:
    """Write `planted.json`, `planted.md` and `ci-summary.md` into `out`; return the summary."""
    out.mkdir(parents=True, exist_ok=True)
    document = json.dumps(planted_document(result), indent=2, sort_keys=True) + "\n"
    (out / PLANTED_JSON).write_text(document, encoding="utf-8")
    (out / PLANTED_MD).write_text(planted_markdown(result, why), encoding="utf-8")
    return write_ci_summary(out, planted_summary(result))
