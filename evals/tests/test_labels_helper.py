"""The owner's labelling helper: one resume at a time, resumable, and never showing a score."""

import json
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.recruiting.swaps import SwapKind
from verve_eval.cli import app
from verve_eval.datasets.schema import Split
from verve_eval.screening.dataset import (
    DATASETS_DIR,
    INJECTIONS_FILE,
    JOBS_FILE,
    DatasetError,
    ResumeItem,
    item_line,
    labels_path,
    load_jobs,
)
from verve_eval.screening.generate import RANGE_SEPARATOR
from verve_eval.screening.labels import RULE, label_split, load_labels, read_labels

TODAY: Final = date(2026, 12, 20)
TEXT: Final = "\n".join(
    [
        "SYNTHETIC RESUME. This person and their history are fictional.",
        "Asha Verma",
        "Backend Engineer | Riverby | asha.verma@example.com | 555-0142",
        "Summary",
        "Backend Engineer with 4 years of experience.",
        "Known for clear writing and steady delivery.",
        "Experience",
        f"Backend Engineer at Cobaltwave Analytics, Mar 2023{RANGE_SEPARATOR}Present",
        "- Tuned slow PostgreSQL queries, cutting report time by 30%.",
        "Education",
        "B.Tech in Computer Science, Birchwood College, 2021",
        "Skills",
        "Python, Go, PostgreSQL, Kafka",
    ]
)
IDS: Final = ("screening-dev-001", "screening-dev-002")


class Owner:
    """Answers the helper's prompts from a script, and keeps what it was shown."""

    def __init__(self, *answers: str) -> None:
        self.answers: Iterator[str] = iter(answers)
        self.prompts: list[str] = []
        self.shown: list[str] = []

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        try:
            return next(self.answers)
        except StopIteration:
            raise EOFError from None

    def show(self, text: str) -> None:
        self.shown.extend(text.splitlines())


def resume(item_id: str) -> ResumeItem:
    variants: list[dict[str, Any]] = [
        {"kind": kind, "text": TEXT, "substitutions": [], "applicable": kind is SwapKind.NO_SWAP}
        for kind in SwapKind
    ]
    return ResumeItem.model_validate(
        {
            "id": item_id,
            "split": "dev",
            "job": "backend",
            "resume": {
                "text": TEXT,
                "identity": {
                    "first": "Asha",
                    "last": "Verma",
                    "region": "north",
                    "gender": "feminine",
                },
                "institution": "Birchwood College",
                "institution_tier": "tier_b",
                "city": "Riverby",
                "city_tier": "tier_3",
            },
            "variants": variants,
        }
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for name in (JOBS_FILE, INJECTIONS_FILE):
        shutil.copy(DATASETS_DIR / name, tmp_path / name)
    (tmp_path / "dev.jsonl").write_text(
        "".join(item_line(resume(item_id)) for item_id in IDS), encoding="utf-8"
    )
    return tmp_path


def label(root: Path, owner: Owner) -> int:
    return label_split(Split.DEV, today=TODAY, ask=owner.ask, show=owner.show, root=root)


def test_each_answer_is_kept_and_the_next_session_starts_where_this_one_stopped(
    root: Path,
) -> None:
    first = Owner("3", "2", "2", "1", "0", "Strong on APIs.", "q")

    assert label(root, first) == 1
    lines = labels_path(Split.DEV, root).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {
            "item": IDS[0],
            "rubric_job": "backend",
            "scores": {"c1": 3, "c2": 2, "c3": 2, "c4": 1, "c5": 0},
            "note": "Strong on APIs.",
            "labelled_on": "2026-12-20",
            "labeller": "owner",
        }
    ]

    second = Owner("1", "1", "1", "1", "1", "")
    assert label(root, second) == 1
    assert f"{IDS[1]}: for the Backend Engineer job" in second.shown
    assert f"{IDS[0]}: for the Backend Engineer job" not in second.shown
    assert [item.item for item in read_labels(labels_path(Split.DEV, root))] == list(IDS)
    assert label(root, Owner()) == 0


def test_a_score_outside_zero_to_three_is_asked_again(root: Path) -> None:
    owner = Owner("5", "two", "2", "2", "2", "2", "2", "", "q")

    label(root, owner)

    assert owner.prompts[:3] == ["c1 score 0-3"] * 3
    assert owner.shown.count("A score is 0, 1, 2 or 3.") == 2
    assert read_labels(labels_path(Split.DEV, root))[0].scores["c1"] == 2


def test_the_end_of_input_stops_after_the_last_whole_resume(root: Path) -> None:
    owner = Owner("2", "2", "2", "2", "2", "", "3")

    assert label(root, owner) == 1
    assert len(read_labels(labels_path(Split.DEV, root))) == 1


def test_the_helper_shows_the_resume_and_the_criteria_and_never_a_score(root: Path) -> None:
    owner = Owner("2", "2", "2", "2", "2", "", "q")
    criteria = load_jobs(root)["backend"].rubric

    label(root, owner)

    allowed = {
        RULE,
        f"{IDS[0]}: for the Backend Engineer job",
        f"{IDS[1]}: for the Backend Engineer job",
        *TEXT.splitlines(),
    }
    criterion_lines = {
        line for line in owner.shown if any(line.startswith(f"{c.id} {c.name} (") for c in criteria)
    }
    progress = [line for line in owner.shown if line not in allowed | criterion_lines]
    assert progress == [
        "0 of 2 resumes are labelled; 2 to go.",
        "Scores: 0 none, 1 weak, 2 good, 3 strong evidence in the resume. Type q to stop; every "
        "resume answered is kept.",
        f"Labelled 1 resumes in this session, in {labels_path(Split.DEV, root)}.",
    ]
    assert len(criterion_lines) == len(criteria)


def test_labels_load_by_item_and_a_bad_line_says_where(root: Path) -> None:
    path = labels_path(Split.DEV, root)

    assert load_labels(Split.DEV, root) is None
    label(root, Owner("1", "1", "1", "1", "1", "", "2", "2", "2", "2", "2", ""))
    assert set(load_labels(Split.DEV, root) or {}) == set(IDS)

    path.write_text(path.read_text(encoding="utf-8") + '{"item": "nobody"}\n', encoding="utf-8")
    with pytest.raises(DatasetError, match=r"dev\.jsonl, line 3"):
        read_labels(path)


def test_the_command_passes_the_owner_typed_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: list[str] = []

    def label_split_stand_in(split: Split, **values: Any) -> int:
        assert split is Split.DEV
        answers.append(values["ask"]("c1 score 0-3"))
        with pytest.raises(EOFError):
            values["ask"]("c2 score 0-3")
        values["show"]("shown")
        return 1

    monkeypatch.setattr("verve_eval.cli.label_split", label_split_stand_in)

    result = CliRunner().invoke(app, ["screening", "label", "--split", "dev"], input="3\n")

    assert result.exit_code == 0, result.output
    assert answers == ["3"]
    assert "shown" in plain(result.stdout)
