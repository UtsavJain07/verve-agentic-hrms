"""Checking the owner's labels: vocabulary, sentence numbers, row hashes, completeness, balance."""

import json
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from verve_eval.cli import app
from verve_eval.judge.items import check_labels, read_items
from verve_eval.judge.schema import JudgeItem, Label, row_hash

FIXTURE: Final = Path(__file__).parent / "fixtures" / "judge" / "labels_synthetic.jsonl"


def split_fixture(folder: Path, change: dict[str, Any] | None = None) -> None:
    """Write the fixture's dev and test items into a folder, one item changed if asked."""
    lines = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    for item in lines:
        if change and item["id"] == change["id"]:
            change["apply"](item)
    folder.mkdir(parents=True, exist_ok=True)
    for split in ("dev", "test"):
        chosen = [item for item in lines if item["split"] == split]
        (folder / f"{split}.jsonl").write_text(
            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in chosen),
            encoding="utf-8",
        )


def test_the_fixture_is_clearly_synthetic_and_its_hashes_hold() -> None:
    items = read_items(FIXTURE)

    labels = [(item, item.label) for item in items if item.label is not None]
    assert len(items) == 42
    assert all(
        label.note == "Synthetic label for tests, not a real judgement." for _, label in labels
    )
    assert all(label.row_sha256 == row_hash(item) for item, label in labels)
    assert all(not item.source.model.startswith("openai/") for item in items)


def test_complete_labels_pass_and_print_completeness_and_balance(tmp_path: Path) -> None:
    split_fixture(tmp_path)

    result = check_labels(tmp_path)

    assert result.passed
    assert result.summary == [
        "dev: 10 of 12 labelled; incorrect 2, partial 3, correct 5; grounded 5, not grounded 5",
        "test: 30 of 30 labelled; incorrect 8, partial 9, correct 13; grounded 16, not grounded 14",
    ]
    assert result.warnings == []


def test_text_changed_after_labelling_is_refused(tmp_path: Path) -> None:
    def reword(item: dict[str, Any]) -> None:
        item["answer_sentences"][0] += " Reworded."

    split_fixture(tmp_path, {"id": "jd-test-005", "apply": reword})

    result = check_labels(tmp_path)

    assert result.problems == ["jd-test-005: the text changed since it was labelled (row hash)"]


def test_sentence_numbers_past_the_answer_are_refused(tmp_path: Path) -> None:
    def past(item: dict[str, Any]) -> None:
        item["label"]["unsupported"] = [2, 7]

    split_fixture(tmp_path, {"id": "jd-test-003", "apply": past})

    assert check_labels(tmp_path).problems == ["jd-test-003: sentence numbers out of range: [7]"]


@pytest.mark.parametrize(
    "spoil",
    [
        lambda item: item["label"].update(correctness="mostly"),
        lambda item: item["label"].update(grounded=True, unsupported=[1]),
        lambda item: item["label"].update(by="judge"),
    ],
    ids=["unknown-level", "grounded-with-sentences", "not-the-owner"],
)
def test_words_outside_the_vocabulary_are_refused(tmp_path: Path, spoil: Any) -> None:
    split_fixture(tmp_path, {"id": "jd-test-002", "apply": spoil})

    (problem,) = check_labels(tmp_path).problems

    assert problem.startswith("test.jsonl line 2: ")


def test_a_rare_class_is_a_warning_not_a_problem(tmp_path: Path) -> None:
    items = [item for item in read_items(FIXTURE) if item.split == "test"]
    correct = [item for item in items if item.label and item.label.correctness == "correct"]
    rest = [item for item in items if item not in correct][:1]
    folder = tmp_path / "judge"
    folder.mkdir()
    chosen = correct + rest
    (folder / "test.jsonl").write_text(
        "".join(json.dumps(i.model_dump(mode="json"), ensure_ascii=False) + "\n" for i in chosen),
        encoding="utf-8",
    )
    (folder / "dev.jsonl").write_text("", encoding="utf-8")

    result = check_labels(folder)

    assert result.passed
    assert any(line.startswith("test: incorrect is 0 of 14 (0%)") for line in result.warnings)


def test_a_missing_split_is_a_problem(tmp_path: Path) -> None:
    assert check_labels(tmp_path).problems == ["dev.jsonl: missing", "test.jsonl: missing"]


def test_the_command_exits_1_on_a_problem(tmp_path: Path) -> None:
    split_fixture(tmp_path)
    runner = CliRunner()

    passed = runner.invoke(app, ["judge", "check-labels", "--folder", str(tmp_path)])
    (tmp_path / "test.jsonl").write_text("{}\n", encoding="utf-8")
    failed = runner.invoke(app, ["judge", "check-labels", "--folder", str(tmp_path)])

    assert passed.exit_code == 0, passed.output
    assert "test: 30 of 30 labelled" in passed.output
    assert failed.exit_code == 1


def test_a_label_is_what_the_sheet_writes() -> None:
    item: JudgeItem = read_items(FIXTURE)[0]
    assert item.label is not None
    written = json.loads(json.dumps(item.label.model_dump(mode="json")))

    assert list(written) == [
        "correctness",
        "grounded",
        "unsupported",
        "note",
        "by",
        "on",
        "row_sha256",
    ]
    assert Label.model_validate(written) == item.label
