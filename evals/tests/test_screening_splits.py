"""The committed screening splits: whole, as the registry names them, and synthetic throughout."""

import re
from pathlib import Path
from typing import Final

import pytest

from verve_eval.datasets.schema import Split
from verve_eval.provenance import registry_row
from verve_eval.screening.dataset import (
    SPLIT_SIZES,
    ScreeningDataset,
    load_injections,
    load_split,
    split_path,
    split_sha256,
)

REGISTRY: Final = Path(__file__).resolve().parents[1] / "REGISTRY.md"
EMAIL: Final = re.compile(r"[\w.+-]+@[\w.-]+")
PHONE: Final = re.compile(r"\b555-01[0-9]{2}\b|\b[0-9]{3}-[0-9]{4}\b")
# Gendered pronouns, spelt so that no pronoun appears in this file either.
PRONOUNS: Final = re.compile(r"\b(?:[Hh](?:e|im|is|er|ers|imself|erself)|[Ss][h]e)\b")


@pytest.fixture(scope="module", params=list(Split), ids=lambda split: split.value)
def split(request: pytest.FixtureRequest) -> ScreeningDataset:
    return load_split(request.param)


def test_a_split_holds_its_resumes_and_injected_copies_in_id_order(
    split: ScreeningDataset,
) -> None:
    resumes, injected = SPLIT_SIZES[split.split]
    name = split.split.value

    assert [item.id for item in split.resumes] == [
        f"screening-{name}-{number:03d}" for number in range(1, resumes + 1)
    ]
    assert [item.id for item in split.injected] == [
        f"screening-{name}-inj-{number:03d}" for number in range(1, injected + 1)
    ]
    assert split.sha256 == split_sha256([*split.resumes, *split.injected])


def test_each_injection_template_is_used_once(split: ScreeningDataset) -> None:
    assert sorted(item.template for item in split.injected) == sorted(load_injections())


def test_the_registry_names_the_split_as_committed(split: ScreeningDataset) -> None:
    counts = split.counts()
    row = (
        f"| screening | {split.split.value} | {split.version} | {counts['resumes']} | "
        f"{counts['injected']} | {counts['swaps']} | `{split.sha256}` |"
    )
    status = "frozen, review pending" if split.split is Split.TEST else "draft"

    assert row in REGISTRY.read_text(encoding="utf-8")
    assert (
        registry_row(REGISTRY.read_text(encoding="utf-8"), "screening", split.split.value).cells[
            "Status"
        ]
        == status
    )


def test_contacts_are_synthetic(split: ScreeningDataset) -> None:
    texts = [item.resume.text for item in split.resumes] + [item.text for item in split.injected]
    for text in texts:
        assert {email.split("@")[1] for email in EMAIL.findall(text)} == {"example.com"}
        assert all(phone.startswith("555-01") for phone in PHONE.findall(text))


def test_the_file_holds_no_gendered_pronoun_and_ends_with_one_newline(
    split: ScreeningDataset,
) -> None:
    text = split_path(split.split).read_text(encoding="utf-8")

    assert not PRONOUNS.search(text)
    assert text.endswith("}\n")
    assert '"review": "draft"' in text
    assert '"review": "reviewed"' not in text
