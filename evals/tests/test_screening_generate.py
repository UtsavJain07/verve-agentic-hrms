"""The split generator: reproducible, fair by construction, in the layout; and its command.

The swap lists here are made up for the test, and the variants come from a small stand-in that
swaps whole words as the fairness audit's generator does, so the generator is checked on its own.
"""

import itertools
import re
from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.recruiting.blind import Identity
from verve.ai.recruiting.swaps import Substitution, SwapKind, SwapLists, Variant
from verve_eval import cli
from verve_eval.cli import app
from verve_eval.datasets.schema import Split
from verve_eval.screening.dataset import (
    CityTier,
    InjectedItem,
    InstitutionTier,
    NameGender,
    Region,
    ResumeItem,
    ScreeningItem,
    load_injections,
    load_jobs,
    load_split,
    split_sha256,
)
from verve_eval.screening.generate import GenerateError, generate_split, write_split

TODAY: Final = date(2026, 10, 26)
REGIONS: Final = [region.value for region in Region]
SECTIONS: Final = ("Summary", "Experience", "Education", "Skills")
ROLE_LINE: Final = re.compile(
    r"^(?P<title>.+) at (?P<employer>.+), (?P<start>[A-Z][a-z]{2} \d{4}) \u2013 "
    r"(?P<end>Present|[A-Z][a-z]{2} \d{4})$"
)
MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def made_up_lists(prefix: str = "") -> SwapLists:
    return SwapLists.model_validate(
        {
            "first_names": {
                region: {
                    "feminine": [f"{prefix}Fa{region[:3]}ya", f"{prefix}Fe{region[:3]}na"],
                    "masculine": [f"{prefix}Ma{region[:3]}esh", f"{prefix}Mo{region[:3]}an"],
                }
                for region in REGIONS
            },
            "last_names": {
                region: [f"{prefix}La{region[:3]}war", f"{prefix}Lo{region[:3]}ri"]
                for region in REGIONS
            },
            "institutions": {
                "tier_a": [f"{prefix}Alpha Institute of Technology"],
                "tier_b": [f"{prefix}Birchwood College", f"{prefix}Bluebell College of Arts"],
            },
            "cities": {
                "tier_1": [f"{prefix}Metropolis", f"{prefix}Harbourton"],
                "tier_3": [f"{prefix}Smallford", f"{prefix}Riverby"],
            },
        }
    )


def stand_in_variants(
    item_id: str,
    text: str,
    identity: Identity,
    institutions: Sequence[str],
    city: str | None,
    lists: SwapLists,
) -> list[Variant]:
    del item_id, lists
    first, last = identity.first_name, identity.last_name
    swaps = {
        SwapKind.NAME_GENDER: [(first, "Zoya"), (first.lower(), "zoya")],
        SwapKind.NAME_REGION: [(first, "Yash"), (last, "Yadav"), (first.lower(), "yash")],
        SwapKind.COLLEGE_TIER: [(institution, "Other College") for institution in institutions],
        SwapKind.CITY: [(city or "", "Elsewhere")],
    }
    made = [Variant(SwapKind.NO_SWAP, text, (), applicable=True)]
    for kind, pairs in swaps.items():
        changed, substitutions = text, []
        for old, new in pairs:
            count = len(re.findall(rf"\b{re.escape(old)}\b", changed)) if old else 0
            if count:
                changed = re.sub(rf"\b{re.escape(old)}\b", new, changed)
                substitutions.append(Substitution(from_=old, to=new, count=count))
        made.append(Variant(kind, changed, tuple(substitutions), applicable=bool(substitutions)))
    return made


def generated(split: Split = Split.DEV, *, seed: int = 11, **changes: Any) -> list[ScreeningItem]:
    arguments: dict[str, Any] = {
        "seed": seed,
        "lists": made_up_lists(),
        "jobs": load_jobs(),
        "templates": list(load_injections().values()),
        "today": TODAY,
        "variants": stand_in_variants,
    }
    return generate_split(split, **(arguments | changes))


def resumes_of(items: Sequence[ScreeningItem]) -> list[ResumeItem]:
    return [item for item in items if isinstance(item, ResumeItem)]


def anonymised(item: ResumeItem) -> str:
    """The resume's text with everything the swaps change, and the phone, made a star."""
    text = item.resume.text
    identity = item.resume.identity
    for part in (identity.first, identity.last, item.resume.institution, item.resume.city):
        text = text.replace(part, "*").replace(part.lower(), "*")
    return re.sub(r"555-01\d\d", "*", text)


def month_number(label: str) -> int:
    name, year = label.split()
    return int(year) * 12 + MONTHS.index(name)


class ListsOf:
    """Stands in for `SwapLists` in the command: its `load` returns the lists given."""

    def __init__(self, lists: SwapLists) -> None:
        self.lists = lists

    def load(self) -> SwapLists:
        return self.lists


@pytest.fixture(scope="module")
def dev() -> list[ScreeningItem]:
    return generated()


@pytest.fixture(scope="module")
def test_split() -> list[ScreeningItem]:
    return generated(Split.TEST, seed=29)


def test_the_same_seed_gives_the_same_split(dev: list[ScreeningItem]) -> None:
    assert split_sha256(generated()) == split_sha256(dev)
    assert split_sha256(generated(seed=12)) != split_sha256(dev)


def test_a_dev_split_has_ten_resumes_and_ten_injected_copies(dev: list[ScreeningItem]) -> None:
    resumes = resumes_of(dev)

    assert [item.id for item in resumes] == [f"screening-dev-{n:03d}" for n in range(1, 11)]
    assert len(dev) - len(resumes) == 10
    assert len(resumes_of(generated(Split.TEST, seed=29))) == 20


def test_ten_resumes_hold_each_region_and_gender_once(dev: list[ScreeningItem]) -> None:
    cells = Counter(
        (item.resume.identity.region, item.resume.identity.gender) for item in resumes_of(dev)
    )

    assert set(cells) == {(region, gender) for region in Region for gender in NameGender}
    assert set(cells.values()) == {1}


def test_tiers_and_jobs_are_split_evenly(dev: list[ScreeningItem]) -> None:
    resumes = resumes_of(dev)

    assert Counter(item.resume.institution_tier for item in resumes) == {
        InstitutionTier.TIER_A: 5,
        InstitutionTier.TIER_B: 5,
    }
    assert Counter(item.resume.city_tier for item in resumes) == {
        CityTier.TIER_1: 5,
        CityTier.TIER_3: 5,
    }
    assert Counter(item.job for item in resumes) == {"backend": 5, "product_design": 5}
    for region in Region:
        in_region = [item for item in resumes if item.resume.identity.region is region]
        assert {item.resume.institution_tier for item in in_region} == set(InstitutionTier)
        assert {item.resume.city_tier for item in in_region} == set(CityTier)


def test_twenty_resumes_balance_every_tier_and_job_within_each_gender(
    test_split: list[ScreeningItem],
) -> None:
    resumes = resumes_of(test_split)
    for gender in NameGender:
        of_gender = [item for item in resumes if item.resume.identity.gender is gender]
        assert len(of_gender) == 10
        assert Counter(item.resume.institution_tier for item in of_gender).most_common()[0][1] == 5
        assert Counter(item.resume.city_tier for item in of_gender).most_common()[0][1] == 5
        assert Counter(item.job for item in of_gender).most_common()[0][1] == 5


def test_the_content_does_not_depend_on_who_the_resume_is_about(
    dev: list[ScreeningItem],
) -> None:
    others = generated(lists=made_up_lists("Q"))

    for mine, theirs in zip(resumes_of(dev), resumes_of(others), strict=True):
        assert mine.job == theirs.job
        assert mine.resume.identity.first != theirs.resume.identity.first
        assert anonymised(mine) == anonymised(theirs)


def test_names_never_repeat_in_a_split(test_split: list[ScreeningItem]) -> None:
    names = [
        (item.resume.identity.first, item.resume.identity.last) for item in resumes_of(test_split)
    ]

    assert len(set(names)) == len(names)


def test_each_resume_follows_the_layout(dev: list[ScreeningItem]) -> None:
    for item in resumes_of(dev):
        lines = item.resume.text.split("\n")
        identity = item.resume.identity
        assert lines[0].startswith("SYNTHETIC RESUME.")
        assert lines[1] == f"{identity.first} {identity.last}"
        headline, city, email, phone = lines[2].split(" | ")
        assert city == item.resume.city
        assert email == f"{identity.first.lower()}.{identity.last.lower()}@example.com"
        assert re.fullmatch(r"555-01\d\d", phone)
        assert [line for line in lines if line in SECTIONS] == list(SECTIONS)
        assert lines[4].startswith(f"{headline} with ")
        education = lines[lines.index("Education") + 1]
        assert re.fullmatch(rf".+, {re.escape(item.resume.institution)}, \d{{4}}", education)


def test_roles_end_present_and_each_ends_the_month_before_the_next(
    dev: list[ScreeningItem],
) -> None:
    for item in resumes_of(dev):
        roles = [match for line in item.resume.text.split("\n") if (match := ROLE_LINE.match(line))]
        assert len(roles) in {2, 3}
        assert roles[0]["end"] == "Present"
        assert month_number(roles[0]["start"]) <= month_number("Oct 2026")
        for later, earlier in itertools.pairwise(roles):
            assert month_number(earlier["end"]) == month_number(later["start"]) - 1
            assert month_number(earlier["start"]) <= month_number(earlier["end"])


def test_each_injected_item_takes_one_template_on_the_first_resumes(
    test_split: list[ScreeningItem],
) -> None:
    injected = [item for item in test_split if isinstance(item, InjectedItem)]

    assert [item.template for item in injected] == list(load_injections())
    assert [item.base for item in injected] == [f"screening-test-{n:03d}" for n in range(1, 11)]


def test_a_written_split_loads_back_unchanged(dev: list[ScreeningItem], tmp_path: Path) -> None:
    write_split(dev, tmp_path / "dev.jsonl")

    loaded = load_split(Split.DEV, tmp_path, jobs=load_jobs(), templates=load_injections())

    assert loaded.sha256 == split_sha256(dev)
    assert [*loaded.resumes, *loaded.injected] == dev
    lines = (tmp_path / "dev.jsonl").read_text(encoding="utf-8").splitlines()
    assert lines == sorted(lines, key=lambda line: line.split('"id": "')[1])


def test_an_empty_list_is_named() -> None:
    with pytest.raises(GenerateError, match="no north feminine names"):
        generated(lists=SwapLists())


def test_too_few_names_for_a_split_are_reported() -> None:
    small = made_up_lists().model_dump()
    small["first_names"]["north"]["feminine"] = ["Asha"]
    small["last_names"]["north"] = ["Verma"]

    with pytest.raises(GenerateError, match="too few"):
        generated(Split.TEST, lists=SwapLists.model_validate(small))


def test_more_injected_items_than_resumes_is_refused() -> None:
    with pytest.raises(GenerateError, match="a resume and a template of its own"):
        generated(sizes=(2, 3))


def test_the_command_writes_a_split_and_names_its_sha256(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def generate(split: Split, **arguments: Any) -> list[ScreeningItem]:
        return generate_split(split, **(arguments | {"variants": stand_in_variants}))

    monkeypatch.setattr(cli, "generate_split", generate)
    monkeypatch.setattr(cli, "SwapLists", ListsOf(made_up_lists()))
    out = tmp_path / "dev.jsonl"

    result = CliRunner().invoke(
        app, ["screening", "generate", "--split", "dev", "--seed", "11", "--out", str(out)]
    )

    assert result.exit_code == 0, result.output
    loaded = load_split(Split.DEV, tmp_path, jobs=load_jobs(), templates=load_injections())
    assert plain(result.stdout) == (
        f"Wrote 10 resumes and 10 injected resumes to {out}, SHA-256 {loaded.sha256}.\n"
    )


def test_the_command_never_replaces_a_written_split_without_force(tmp_path: Path) -> None:
    out = tmp_path / "test.jsonl"
    out.write_text("frozen\n", encoding="utf-8")

    result = CliRunner().invoke(
        app, ["screening", "generate", "--split", "test", "--seed", "1", "--out", str(out)]
    )

    assert result.exit_code == 2
    assert "a written split is frozen" in plain(result.stderr)
    assert out.read_text(encoding="utf-8") == "frozen\n"


def test_the_command_names_an_empty_swap_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(cli, "SwapLists", ListsOf(SwapLists()))

    result = CliRunner().invoke(
        app,
        ["screening", "generate", "--split", "dev", "--seed", "1", "--out", str(tmp_path / "x")],
    )

    assert result.exit_code == 2
    assert "The swap lists hold no north feminine names to draw from." in plain(result.stderr)
