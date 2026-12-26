"""The owner's labels: a score of 0 to 3 per criterion of each resume, given by hand.

`label_split` shows one resume's text and its job's criteria at a time, asks a score for each
criterion and an optional note, and appends the line to `labels/<split>.jsonl` at once, so a
session stopped part way loses nothing and the next one starts at the first resume without a
label. It reads the split and the jobs only: it never calls a model, never reads a report, and
so never shows a model's score that could anchor the owner's.

Labels are the owner's alone. Nothing in the suite writes them, and agreement stays "BLOCKED, no
labels" until the owner has written some.
"""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from verve.ai.recruiting.rubric import RubricCriterion
from verve_eval.datasets.schema import Split
from verve_eval.screening.dataset import (
    DATASETS_DIR,
    DatasetError,
    LabelLine,
    ResumeItem,
    ScreeningJob,
    first_error,
    labels_path,
    load_jobs,
    load_split,
)

SCORES: Final = ("0", "1", "2", "3")
STOP: Final = "q"
SCALE: Final = "0 none, 1 weak, 2 good, 3 strong evidence in the resume"
RULE: Final = "-" * 72

type Ask = Callable[[str], str]
type Show = Callable[[str], None]


class StopLabelling(Exception):  # noqa: N818 - a request to stop, not an error
    """The owner asked to stop."""


def read_labels(path: Path) -> list[LabelLine]:
    """Return the labels a file holds, in file order; none when it does not exist.

    Raises:
        DatasetError: If a line is not a valid label.
    """
    if not path.is_file():
        return []
    labels: list[LabelLine] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            labels.append(LabelLine.model_validate_json(line))
        except ValidationError as error:
            raise DatasetError(f"{path.name}, line {number}: {first_error(error)}") from error
    return labels


def load_labels(split: Split, root: Path = DATASETS_DIR) -> dict[str, LabelLine] | None:
    """Return a split's labels by item, the last line of an item winning; `None` with no file."""
    path = labels_path(split, root)
    if not path.is_file():
        return None
    return {label.item: label for label in read_labels(path)}


def label_split(
    split: Split,
    *,
    today: date,
    ask: Ask,
    show: Show,
    root: Path = DATASETS_DIR,
) -> int:
    """Ask the owner to label the split's resumes that have no label yet, one at a time.

    Args:
        split: The split.
        today: The date each label is written on.
        ask: Shows a prompt and returns the answer; `q` stops after the last whole resume.
        show: Shows text.
        root: The folder of the split, the jobs and the labels.

    Returns:
        How many resumes were labelled in this session.
    """
    jobs = load_jobs(root)
    dataset = load_split(split, root, jobs=jobs)
    path = labels_path(split, root)
    done = {label.item for label in read_labels(path)}
    waiting = [item for item in dataset.resumes if item.id not in done]
    show(f"{len(done)} of {len(dataset.resumes)} resumes are labelled; {len(waiting)} to go.")
    show(f"Scores: {SCALE}. Type {STOP} to stop; every resume answered is kept.")
    labelled = 0
    for item in waiting:
        try:
            label = label_resume(item, jobs[item.job], today=today, ask=ask, show=show)
        except (StopLabelling, EOFError):
            break
        append_label(path, label)
        labelled += 1
    show(f"Labelled {labelled} resumes in this session, in {path}.")
    return labelled


def label_resume(
    item: ResumeItem, job: ScreeningJob, *, today: date, ask: Ask, show: Show
) -> LabelLine:
    """Show one resume and its job's criteria, and ask a score for each and a note.

    Raises:
        StopLabelling: If the owner typed `q`.
    """
    show(RULE)
    show(f"{item.id}: for the {job.title} job")
    show(RULE)
    show(item.resume.text)
    show(RULE)
    scores = {criterion.id: ask_score(criterion, ask=ask, show=show) for criterion in job.rubric}
    note = ask("Note (optional, Enter to skip)").strip()
    if note == STOP:
        raise StopLabelling
    return LabelLine(item=item.id, rubric_job=job.id, scores=scores, note=note, labelled_on=today)


def ask_score(criterion: RubricCriterion, *, ask: Ask, show: Show) -> int:
    """Ask a criterion's score until the answer is 0 to 3.

    Raises:
        StopLabelling: If the owner typed `q`.
    """
    must = ", must have" if criterion.must_have else ""
    heading = f"{criterion.id} {criterion.name} (weight {criterion.weight}{must})"
    show(f"{heading}: {criterion.description}")
    while True:
        answer = ask(f"{criterion.id} score 0-3").strip().lower()
        if answer == STOP:
            raise StopLabelling
        if answer in SCORES:
            return int(answer)
        show("A score is 0, 1, 2 or 3.")


def append_label(path: Path, label: LabelLine) -> None:
    """Append one label as a line of JSON, creating the file and its folder when needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(label.model_dump(mode="json"), ensure_ascii=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(line + "\n")
