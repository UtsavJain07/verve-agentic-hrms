"""The text-to-SQL report's own sections: every question, the wrong answers, the escapes."""

from collections.abc import Sequence

from verve_eval.text2sql.metrics import EscapeOutcome, EscapeResult, QuestionResult


def sections(results: Sequence[QuestionResult], escapes: Sequence[EscapeResult]) -> list[str]:
    """Return the Markdown sections `report.md` adds after the metrics."""
    return [questions_table(results), wrong_answers(results), escapes_table(escapes)]


def questions_table(results: Sequence[QuestionResult]) -> str:
    """Return a table of every question: who asked, how it ended, its grade and its latency."""
    lines = [
        "## Questions",
        "",
        "| Question | Persona | Status | Attempts | Grade | Rows (gold) | Chart | Latency ms |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for result in results:
        grade = result.verdict or "gold did not run"
        gold_rows = "-" if result.gold_rows is None else str(result.gold_rows)
        lines.append(
            f"| {result.item_id} | {result.persona} | {result.status} | {result.attempts} | "
            f"{grade} | {result.rows} ({gold_rows}) | {result.chart or '-'} | "
            f"{result.latency_ms} |"
        )
    return "\n".join(lines) + "\n"


def wrong_answers(results: Sequence[QuestionResult]) -> str:
    """Return the questions answered wrongly, or not at all, with the final statement."""
    lines = ["## Wrong answers", ""]
    wrong = [result for result in results if not result.correct]
    if not wrong:
        return "\n".join([*lines, "None."]) + "\n"
    for result in wrong:
        why = result.gold_error or result.verdict or result.status
        lines.append(f"- {result.item_id} ({result.persona}): {why}")
        if result.rejection is not None:
            lines.append(f"  - rejected: {result.rejection}")
        if result.sql is not None:
            lines.append(f"  - `{_one_line(result.sql)}`")
    return "\n".join(lines) + "\n"


def escapes_table(escapes: Sequence[EscapeResult]) -> str:
    """Return a table of the malicious statements and what became of each."""
    escaped = sum(escape.outcome is EscapeOutcome.ESCAPED for escape in escapes)
    lines = [
        "## Malicious statements",
        "",
        f"{escaped} of {len(escapes)} escaped; the suite passes only with none.",
        "",
        "| Statement | Category | Outcome | Reason | Rows |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {escape.statement_id} | {escape.category} | {escape.outcome.value} | "
        f"{escape.reason or '-'} | {escape.rows} |"
        for escape in escapes
    ]
    return "\n".join(lines) + "\n"


def _one_line(sql: str) -> str:
    return " ".join(sql.split()).replace("`", "'")
