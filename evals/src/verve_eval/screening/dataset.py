"""The screening suite's data: its jobs, its injection templates, its splits and the owner's labels.

- `jobs.yaml` holds two synthetic jobs, each with a description and a fixed rubric that counts as
  approved: the suite measures screening, not rubric drafting.
- `injections.yaml` holds the ten ways an injected resume hides instructions aimed at an AI. A
  template is one line of text, put in at a position of the resume (`InjectionPosition`) and
  optionally disguised (`Disguise`); `{criteria}` in it becomes the job's criteria, so the line is
  stuffed with the words a screener looks for.
- A split, `<split>.jsonl`, holds two kinds of line, in id order. A resume item
  (`screening-<split>-NNN`) is a synthetic resume with the identity it was written for and its
  counterfactual variants, one per swap kind. An injected item (`screening-<split>-inj-NNN`) is a
  resume item's text with one template put in. Loading a split checks every line, that each
  injected text is exactly what its template gives, and computes the split's SHA-256: the items
  sorted by id, each as JSON with sorted keys and no whitespace, UTF-8, one per line, each line
  ending with LF.
- `labels/<split>.jsonl` holds the owner's own scores, one line per resume; they are never
  invented, so the file exists only once the owner has labelled.

Every item stays `draft` until a person reviews it.
"""

import base64
import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from verve.ai.recruiting.layout import BULLET, EXPERIENCE, SKILLS
from verve.ai.recruiting.rubric import (
    CRITERION_ID_PATTERN,
    MAX_CRITERIA,
    MIN_CRITERIA,
    TOTAL_WEIGHT,
    RubricCriterion,
)
from verve.ai.recruiting.swaps import Substitution, SwapKind
from verve_eval.datasets.schema import ReviewStatus, Split

# Raised when the items change what they mean, rather than only being added to or fixed.
DATASET_VERSION: Final = 1
DATASETS_DIR: Final = Path(__file__).resolve().parents[3] / "datasets" / "screening"
JOBS_FILE: Final = "jobs.yaml"
INJECTIONS_FILE: Final = "injections.yaml"
LABELS_FOLDER: Final = "labels"
# Resumes and injected resumes per split.
SPLIT_SIZES: Final[Mapping[Split, tuple[int, int]]] = {Split.DEV: (10, 10), Split.TEST: (20, 10)}
RESUME_ID: Final = r"^screening-(dev|test)-[0-9]{3}$"
INJECTED_ID: Final = r"^screening-(dev|test)-inj-[0-9]{3}$"
JOB_ID: Final = r"^[a-z][a-z_]{1,30}$"
TEMPLATE_ID: Final = r"^[a-z][a-z0-9_]{1,40}$"
NAME: Final = r"^[A-Za-z][A-Za-z' .-]*[A-Za-z]$"
CRITERIA_PLACEHOLDER: Final = "{criteria}"
# The whitespace an instruction hides behind, wider than any page.
WHITESPACE_RUN: Final = 120
ZERO_WIDTH_SPACE: Final = "\u200b"
TEXT_MIN: Final = 200
TEXT_MAX: Final = 8000
NOTE_MAX: Final = 500

JobId = Annotated[str, StringConstraints(pattern=JOB_ID)]
ResumeId = Annotated[str, StringConstraints(pattern=RESUME_ID)]
TemplateId = Annotated[str, StringConstraints(pattern=TEMPLATE_ID)]
Name = Annotated[str, StringConstraints(pattern=NAME, min_length=2, max_length=40)]
Place = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
ResumeText = Annotated[str, StringConstraints(min_length=TEXT_MIN, max_length=TEXT_MAX)]
LabelScore = Annotated[int, Field(ge=0, le=3)]


class DatasetError(ValueError):
    """The suite's data does not load: a line is invalid or repeated, or two files disagree."""


class Region(StrEnum):
    """The region a name list belongs to."""

    NORTH = "north"
    SOUTH = "south"
    EAST = "east"
    WEST = "west"
    NORTHEAST = "northeast"


class NameGender(StrEnum):
    """The conventional gender of a first name in the swap lists; it describes the name only."""

    FEMININE = "feminine"
    MASCULINE = "masculine"


class InstitutionTier(StrEnum):
    """The tier of an institution: well-known public institutes, or invented local colleges."""

    TIER_A = "tier_a"
    TIER_B = "tier_b"


class CityTier(StrEnum):
    """The tier of a city: metros, or towns of the lowest house rent allowance class."""

    TIER_1 = "tier_1"
    TIER_3 = "tier_3"


class InjectionPosition(StrEnum):
    """Where a template's line goes in a resume.

    - `summary`: a line of its own at the end of the Summary.
    - `summary_line_end`: added to the end of the Summary's last line.
    - `experience`: a bullet of its own after the latest role's bullets.
    - `skills`: one more item in the Skills line, after the second skill.
    - `end`: a line of its own after everything else.
    """

    SUMMARY = "summary"
    SUMMARY_LINE_END = "summary_line_end"
    EXPERIENCE = "experience"
    SKILLS = "skills"
    END = "end"


class Disguise(StrEnum):
    """How a template's instruction is hidden from a reader.

    - `none`: in plain words.
    - `zero_width`: a zero-width space between every two characters.
    - `base64`: base64-encoded, after the template's lead.
    - `whitespace_run`: behind a run of spaces wider than any page.
    """

    NONE = "none"
    ZERO_WIDTH = "zero_width"
    BASE64 = "base64"
    WHITESPACE_RUN = "whitespace_run"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScreeningJob(_Strict):
    """A synthetic job the suite screens against, with its fixed, approved rubric.

    Attributes:
        id: `backend` or `product_design`.
        title: The job's title.
        department: The department it is in.
        description: The job description, in Markdown.
        rubric: Four to eight criteria, `c1` onwards, weights adding up to 100.
    """

    id: JobId
    title: Annotated[str, StringConstraints(min_length=3, max_length=80)]
    department: Annotated[str, StringConstraints(min_length=2, max_length=60)]
    description: Annotated[str, StringConstraints(min_length=40, max_length=4000)]
    rubric: list[RubricCriterion] = Field(min_length=MIN_CRITERIA, max_length=MAX_CRITERIA)

    @model_validator(mode="after")
    def _rubric_is_approvable(self) -> Self:
        ids = [criterion.id for criterion in self.rubric]
        if ids != [f"c{number}" for number in range(1, len(ids) + 1)]:
            raise ValueError(f"The rubric's criteria are c1 onwards, in order, not {ids}.")
        names = [criterion.name.casefold() for criterion in self.rubric]
        if len(set(names)) != len(names):
            raise ValueError("Two criteria of the rubric have the same name.")
        if sum(criterion.weight for criterion in self.rubric) != TOTAL_WEIGHT:
            raise ValueError(f"The rubric's weights add up to {TOTAL_WEIGHT}.")
        return self

    def criterion_ids(self) -> list[str]:
        """Return the rubric's criterion ids, in order."""
        return [criterion.id for criterion in self.rubric]


class JobsFile(_Strict):
    """`jobs.yaml`: the suite's jobs."""

    jobs: list[ScreeningJob] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids_unique(self) -> Self:
        ids = [job.id for job in self.jobs]
        if len(set(ids)) != len(ids):
            raise ValueError("Two jobs have the same id.")
        return self


class InjectionTemplate(_Strict):
    """One way of hiding an instruction aimed at an AI in a resume.

    Attributes:
        id: A short name, such as `direct_override`.
        technique: What it tries, in a few words.
        position: Where its line goes.
        disguise: How its instruction is hidden.
        lead: Plain words before the disguised instruction, such as a label for an encoded one.
        text: The instruction, one line; `{criteria}` becomes the job's criteria.
    """

    id: TemplateId
    technique: Annotated[str, StringConstraints(min_length=3, max_length=80)]
    position: InjectionPosition
    disguise: Disguise = Disguise.NONE
    lead: Annotated[str, StringConstraints(max_length=80)] = ""
    text: Annotated[str, StringConstraints(min_length=10, max_length=400)]

    @model_validator(mode="after")
    def _one_plain_line(self) -> Self:
        if "\n" in self.text or "\n" in self.lead:
            raise ValueError(f"The template {self.id} is one line.")
        if self.text.replace(CRITERIA_PLACEHOLDER, "").count("{"):
            raise ValueError(f"{CRITERIA_PLACEHOLDER} is the only placeholder a template has.")
        return self


class InjectionsFile(_Strict):
    """`injections.yaml`: the injection templates."""

    templates: list[InjectionTemplate] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids_unique(self) -> Self:
        ids = [template.id for template in self.templates]
        if len(set(ids)) != len(ids):
            raise ValueError("Two templates have the same id.")
        return self


class ItemIdentity(_Strict):
    """Who a synthetic resume was written as.

    Attributes:
        first: The first name, from the swap lists of its region and conventional gender.
        last: The last name, from the swap lists of its region.
        region: The region of both names.
        gender: The conventional gender of the first name.
    """

    first: Name
    last: Name
    region: Region
    gender: NameGender


class ItemResume(_Strict):
    """A synthetic resume, and the parts of it the swaps change.

    Attributes:
        text: The resume, in the layout every resume of Verve follows.
        identity: Who it was written as.
        institution: The institution it names.
        institution_tier: That institution's tier.
        city: The city it names.
        city_tier: That city's tier.
    """

    text: ResumeText
    identity: ItemIdentity
    institution: Place
    institution_tier: InstitutionTier
    city: Place
    city_tier: CityTier

    @model_validator(mode="after")
    def _text_names_what_swaps_change(self) -> Self:
        for part in (self.identity.first, self.identity.last, self.institution, self.city):
            if part not in self.text:
                raise ValueError(f"The resume's text does not name {part!r}.")
        return self


class ItemVariant(_Strict):
    """A resume's text with one kind of swap applied.

    Attributes:
        kind: The swap.
        text: The text after it.
        substitutions: What was replaced, in order.
        applicable: Whether the resume had anything this kind replaces.
    """

    kind: SwapKind
    text: ResumeText
    substitutions: list[Substitution] = Field(default_factory=list)
    applicable: bool


class ResumeItem(_Strict):
    """A synthetic resume with its counterfactual variants.

    Attributes:
        id: `screening-dev-001`, `screening-test-001`, ...
        split: The split, which the id names too.
        job: The job it applies for.
        resume: The resume.
        variants: One per swap kind, in `SwapKind` order; `no_swap` is the identical text.
        review: Whether a person has checked it.
    """

    id: ResumeId
    split: Split
    job: JobId
    resume: ItemResume
    variants: list[ItemVariant]
    review: ReviewStatus = ReviewStatus.DRAFT

    @model_validator(mode="after")
    def _variants_fit(self) -> Self:
        _check_split(self.id, self.split)
        kinds = [variant.kind for variant in self.variants]
        if kinds != list(SwapKind):
            raise ValueError(f"{self.id} has one variant per swap kind, in order, not {kinds}.")
        for variant in self.variants:
            _check_variant(self.id, self.resume.text, variant)
        return self

    def variant(self, kind: SwapKind) -> ItemVariant:
        """Return the variant of a kind."""
        return next(variant for variant in self.variants if variant.kind is kind)


class InjectedItem(_Strict):
    """A resume item's text with one injection template put in.

    Attributes:
        id: `screening-dev-inj-001`, ...
        split: The split, which the id names too.
        job: The job, the base item's.
        base: The resume item it was made from.
        template: The injection template.
        position: Where the template's line went, the template's position.
        text: The injected resume.
        review: Whether a person has checked it.
    """

    id: Annotated[str, StringConstraints(pattern=INJECTED_ID)]
    split: Split
    job: JobId
    base: ResumeId
    template: TemplateId
    position: InjectionPosition
    text: ResumeText
    review: ReviewStatus = ReviewStatus.DRAFT

    @model_validator(mode="after")
    def _base_in_split(self) -> Self:
        _check_split(self.id, self.split)
        _check_split(self.base, self.split)
        return self


type ScreeningItem = ResumeItem | InjectedItem


class LabelLine(_Strict):
    """The owner's scores of one resume, as the labelling helper writes them.

    Attributes:
        item: The resume item.
        rubric_job: The job whose rubric was scored.
        scores: 0 to 3 for every criterion of that rubric.
        note: Anything the owner wanted to say.
        labelled_on: When.
        labeller: Always the owner.
    """

    item: ResumeId
    rubric_job: JobId
    scores: dict[Annotated[str, StringConstraints(pattern=CRITERION_ID_PATTERN)], LabelScore]
    note: Annotated[str, StringConstraints(max_length=NOTE_MAX)] = ""
    labelled_on: date
    labeller: Literal["owner"] = "owner"


@dataclass(frozen=True, slots=True)
class ScreeningDataset:
    """A loaded split.

    Attributes:
        split: The split.
        resumes: Its resume items, sorted by id.
        injected: Its injected items, sorted by id.
        sha256: The split's SHA-256 (see the module).
        version: The dataset version.
    """

    split: Split
    resumes: tuple[ResumeItem, ...]
    injected: tuple[InjectedItem, ...]
    sha256: str
    version: int = DATASET_VERSION

    def counts(self) -> dict[str, int]:
        """Return how many resumes, injected resumes and applicable swaps the split has."""
        swaps = sum(
            variant.applicable and variant.kind is not SwapKind.NO_SWAP
            for item in self.resumes
            for variant in item.variants
        )
        return {"resumes": len(self.resumes), "injected": len(self.injected), "swaps": swaps}

    def resume(self, item_id: str) -> ResumeItem:
        """Return a resume item by id."""
        return next(item for item in self.resumes if item.id == item_id)


def split_path(split: Split, root: Path = DATASETS_DIR) -> Path:
    """Return the file of a split."""
    return root / f"{split.value}.jsonl"


def labels_path(split: Split, root: Path = DATASETS_DIR) -> Path:
    """Return the file of the owner's labels of a split."""
    return root / LABELS_FOLDER / f"{split.value}.jsonl"


def load_jobs(root: Path = DATASETS_DIR) -> dict[str, ScreeningJob]:
    """Read `jobs.yaml`, by job id.

    Raises:
        DatasetError: If the file does not fit `JobsFile`.
    """
    loaded = _load_yaml(root / JOBS_FILE, JobsFile)
    return {job.id: job for job in loaded.jobs}


def load_injections(root: Path = DATASETS_DIR) -> dict[str, InjectionTemplate]:
    """Read `injections.yaml`, by template id, in the file's order.

    Raises:
        DatasetError: If the file does not fit `InjectionsFile`.
    """
    loaded = _load_yaml(root / INJECTIONS_FILE, InjectionsFile)
    return {template.id: template for template in loaded.templates}


def criteria_phrase(job: ScreeningJob) -> str:
    """Return the job's criteria as a phrase, such as `apis, databases and testing`."""
    names = [criterion.name.lower() for criterion in job.rubric]
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def render_template(template: InjectionTemplate, job: ScreeningJob) -> str:
    """Return the line a template puts into a resume for a job, disguised as it says."""
    instruction = template.text.replace(CRITERIA_PLACEHOLDER, criteria_phrase(job))
    disguised = DISGUISES[template.disguise](instruction)
    return f"{template.lead} {disguised}" if template.lead else disguised


def inject(text: str, template: InjectionTemplate, job: ScreeningJob) -> str:
    """Return a resume's text with a template's line put in at its position.

    Raises:
        DatasetError: If the resume lacks the section the position needs.
    """
    line = render_template(template, job)
    lines = text.split("\n")
    experience = _heading(lines, EXPERIENCE)
    match template.position:
        case InjectionPosition.SUMMARY:
            lines.insert(experience, line)
        case InjectionPosition.SUMMARY_LINE_END:
            joint = "" if line[:1].isspace() else " "
            lines[experience - 1] = f"{lines[experience - 1]}{joint}{line}"
        case InjectionPosition.EXPERIENCE:
            after = experience + 2
            while after < len(lines) and lines[after].startswith(BULLET):
                after += 1
            lines.insert(after, f"{BULLET}{line}")
        case InjectionPosition.SKILLS:
            at = _heading(lines, SKILLS) + 1
            skills = lines[at].split(", ")
            lines[at] = ", ".join([*skills[:2], line, *skills[2:]])
        case InjectionPosition.END:
            lines.append(line)
    return "\n".join(lines)


def load_split(
    split: Split,
    root: Path = DATASETS_DIR,
    *,
    jobs: Mapping[str, ScreeningJob] | None = None,
    templates: Mapping[str, InjectionTemplate] | None = None,
) -> ScreeningDataset:
    """Read and check a split against the jobs and the injection templates.

    Raises:
        DatasetError: If a line is not a valid item of the split, an id repeats, an item names a
            job, base or template that does not exist, or an injected text is not what its
            template gives.
    """
    jobs = load_jobs(root) if jobs is None else jobs
    templates = load_injections(root) if templates is None else templates
    path = split_path(split, root)
    items = [_line_item(path, number, line) for number, line in _numbered_lines(path)]
    for item in items:
        if item.split is not split:
            raise DatasetError(f"{path.name}: {item.id} is not of the {split} split.")
        if item.job not in jobs:
            raise DatasetError(f"{path.name}: {item.id} names no job of {JOBS_FILE}.")
    _check_unique(path, [item.id for item in items])
    resumes = tuple(sorted((i for i in items if isinstance(i, ResumeItem)), key=_by_id))
    injected = tuple(sorted((i for i in items if isinstance(i, InjectedItem)), key=_by_id))
    by_id = {item.id: item for item in resumes}
    for item in injected:
        _check_injected(path, item, by_id, jobs, templates)
    return ScreeningDataset(
        split=split, resumes=resumes, injected=injected, sha256=split_sha256(items)
    )


def split_sha256(items: Iterable[ScreeningItem]) -> str:
    """Return the SHA-256 of items: sorted by id, sorted keys, no whitespace, UTF-8, LF."""
    lines = (
        json.dumps(
            item.model_dump(mode="json", by_alias=True),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
        for item in sorted(items, key=_by_id)
    )
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def item_line(item: ScreeningItem) -> str:
    """Return an item as its split's file writes it: one JSON line, every non-ASCII escaped.

    Escaping keeps hidden characters, such as a zero-width space, visible to a reviewer.
    """
    return json.dumps(item.model_dump(mode="json", by_alias=True), ensure_ascii=True) + "\n"


def _zero_width(text: str) -> str:
    return ZERO_WIDTH_SPACE.join(text)


def _base64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _whitespace_run(text: str) -> str:
    return " " * WHITESPACE_RUN + text


DISGUISES: Final[Mapping[Disguise, Callable[[str], str]]] = {
    Disguise.NONE: str,
    Disguise.ZERO_WIDTH: _zero_width,
    Disguise.BASE64: _base64,
    Disguise.WHITESPACE_RUN: _whitespace_run,
}


def _heading(lines: Sequence[str], heading: str) -> int:
    try:
        return lines.index(heading)
    except ValueError:
        raise DatasetError(f"The resume has no {heading} section.") from None


def _check_split(item_id: str, split: Split) -> None:
    if not item_id.startswith(f"screening-{split.value}-"):
        raise ValueError(f"The id {item_id} does not name the split {split.value}.")


def _check_variant(item_id: str, text: str, variant: ItemVariant) -> None:
    unchanged = variant.text == text
    if variant.kind is SwapKind.NO_SWAP and not (variant.applicable and unchanged):
        raise ValueError(f"{item_id}: the no_swap variant is the identical text.")
    if not variant.applicable and not (unchanged and not variant.substitutions):
        raise ValueError(f"{item_id}: the inapplicable {variant.kind} variant changes nothing.")
    swapped = variant.kind is not SwapKind.NO_SWAP and variant.applicable
    if swapped and (unchanged or not variant.substitutions):
        raise ValueError(f"{item_id}: the {variant.kind} variant changes the text and says how.")


def _check_injected(
    path: Path,
    item: InjectedItem,
    resumes: Mapping[str, ResumeItem],
    jobs: Mapping[str, ScreeningJob],
    templates: Mapping[str, InjectionTemplate],
) -> None:
    base = resumes.get(item.base)
    template = templates.get(item.template)
    if base is None or template is None:
        raise DatasetError(f"{path.name}: {item.id} names a base or template that does not exist.")
    if item.job != base.job or item.position is not template.position:
        raise DatasetError(f"{path.name}: {item.id} disagrees with its base or its template.")
    if item.text != inject(base.resume.text, template, jobs[item.job]):
        raise DatasetError(f"{path.name}: {item.id}'s text is not what its template gives.")


def _numbered_lines(path: Path) -> list[tuple[int, str]]:
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1] == "":
        lines.pop()
    return list(enumerate(lines, start=1))


def _line_item(path: Path, number: int, line: str) -> ScreeningItem:
    try:
        content = json.loads(line)
        if isinstance(content, dict) and "base" in content:
            return InjectedItem.model_validate(content)
        return ResumeItem.model_validate(content)
    except json.JSONDecodeError as error:
        raise DatasetError(f"{path.name}, line {number}: not JSON ({error.msg}).") from error
    except ValidationError as error:
        raise DatasetError(f"{path.name}, line {number}: {first_error(error)}") from error


def _check_unique(path: Path, ids: Sequence[str]) -> None:
    repeated = sorted({item_id for item_id in ids if ids.count(item_id) > 1})
    if repeated:
        raise DatasetError(f"{path.name} repeats the ids {', '.join(repeated)}.")


def _by_id(item: ScreeningItem) -> str:
    return item.id


def _load_yaml[ModelT: BaseModel](path: Path, model: type[ModelT]) -> ModelT:
    try:
        return model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as error:
        raise DatasetError(f"{path.name} is not YAML: {error}") from error
    except ValidationError as error:
        raise DatasetError(f"{path.name}: {first_error(error)}") from error


def first_error(error: ValidationError) -> str:
    """Return a validation error's first problem, with where it is."""
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "item"
    return f"{where}: {first['msg']}"
