"""The judge's items on disk, how they are built from recorded answers, and the labels' checks.

Items live in `evals/datasets/judge/{dev,test}.jsonl`, one JSON object a line, written as the
labelling sheet's `--apply` writes them (`json.dumps(item, ensure_ascii=False)`, keys in schema
order, LF), so an item nobody marked stays byte for byte. A file may hold items of both splits (the
synthetic label fixture does); a split's items are the lines whose `split` is it.

**Building** (`build_items`, `verve-eval judge build`) reads the committed recordings of the dev
suites (`rag-dev`, `agent-dev`, `e2e`, and any suite weaker answers are recorded into, with the
retrieval setting that gave them) and keeps the entries that are a flow's final answer
(`knowledge.answer`, `copilot.synthesize`, `copilot.direct`) answered by a live model. It leaves out
answers a `qwen/` model wrote (the judge's own family), answers of more than 20 sentences, and
repeated answers to one question. Each answer is joined to its dev dataset item by its question (the
RAG question, or the agent task's first message) for the asker and what a good answer holds; only
dev datasets are opened. The evidence is the sources a policy answer cited, or every tool result a
copilot answer had, each cut at 1,500 characters. A `NOT_COVERED` reply is shown as
`ABSTENTION_SENTENCE`.

Each candidate gets a model-free band: an abstention; else all, some or none of the dataset's key
facts found (`rag.metrics.fact_found`); else `no_facts`. The build keeps up to `need` (120),
about equal per band where the bands allow, then splits them 40 dev and 80 test, stratified by
band and flow, from a generator seeded with 2026, and numbers each split in a seeded order. Items
are written without labels and without any verdict. A band under 30, or fewer candidates than
`need`, is reported as a shortfall: more answers must be recorded before the build is run again.

**Checking labels** (`check_labels`, `verve-eval judge check-labels`): every line parses, the
vocabulary holds, sentence numbers are in range, and each label's `row_sha256` matches the text
the owner read; completeness and class balance are printed per split, and a class under 10% of a
split is a warning (kappa is unstable at low prevalence; nothing is relabelled).
"""

import hashlib
import json
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from verve.ai.text.sentences import split_sentences
from verve_eval.agent.dataset import DATASETS_DIR as AGENT_DATASETS
from verve_eval.agent.dataset import load_tasks
from verve_eval.agent.schema import AgentTask
from verve_eval.datasets.loader import DATASETS_DIR as RAG_DATASETS
from verve_eval.datasets.loader import load_split
from verve_eval.datasets.schema import ItemKind, RagItem, Split
from verve_eval.judge.schema import (
    CORRECTNESS_LEVELS,
    EVIDENCE_MAX,
    SENTENCES_MAX,
    Evidence,
    Expected,
    JudgeItem,
    JudgeSource,
    JudgeSuite,
    Setting,
    row_hash,
)
from verve_eval.rag.metrics import fact_found

JUDGE_DIR: Final = Path(__file__).resolve().parents[3] / "datasets" / "judge"
CASSETTES_DIR: Final = Path(__file__).resolve().parents[3] / "cassettes"
DATASET_VERSION: Final = 1
JudgeSplit = Literal["dev", "test"]
Band = Literal["abstain", "all", "some", "none", "no_facts"]
BANDS: Final[tuple[Band, ...]] = ("abstain", "all", "some", "none", "no_facts")

# The recordings read by default, each with the retrieval setting its answers had.
DEFAULT_SOURCES: Final[tuple[tuple[str, Setting], ...]] = (
    ("rag-dev", "default"),
    ("agent-dev", "default"),
    ("e2e", "default"),
)
# A flow's final answer, by prompt id, and the flow it belongs to outside the browser journeys.
FINAL_PROMPTS: Final[Mapping[str, JudgeSuite]] = {
    "knowledge.answer": "rag",
    "copilot.synthesize": "agent",
    "copilot.direct": "agent",
}
JOURNEYS: Final = "e2e"
LIVE: Final = "live"
FAKE_PREFIX: Final = "fake/"
SAME_FAMILY_PREFIX: Final = "qwen/"
NOT_COVERED: Final = "NOT_COVERED"
ABSTENTION_SENTENCE: Final = "The policies shown do not cover this question."
CUT_MARK: Final = "…"
UNKNOWN_ASKER: Final = "unknown"
SEED: Final = 2026
NEED: Final = 120
DEV_SHARE: Final = 1 / 3
BAND_FLOOR: Final = 30
RARE_CLASS: Final = 0.10

POLICY_SOURCE: Final = re.compile(
    r'<source id="(?P<number>[0-9]+)"(?P<attributes>[^>]*)>\n?(?P<text>.*?)\n?</source>', re.DOTALL
)
TITLE: Final = re.compile(r'title="(?P<title>[^"]*)"')
QUESTION_LINE: Final = re.compile(r"^Question: (?P<question>.+)$", re.MULTILINE)
TAGGED_QUESTION: Final = re.compile(r"<question>(?P<question>.*?)</question>", re.DOTALL)
SOURCES_BLOCK: Final = re.compile(r"<sources>\n?(?P<body>.*?)\n?</sources>", re.DOTALL)
NUMBERED_SOURCE: Final = re.compile(r"^\[(?P<number>[0-9]+)\] ", re.MULTILINE)
CITATION: Final = re.compile(r"\[(?P<numbers>[0-9]+(?:\s*,\s*[0-9]+)*)\]")
DATA_TAG: Final = re.compile(r'</?data(?: kind="[a-z_]+")?>')


def items_path(split: JudgeSplit, folder: Path = JUDGE_DIR) -> Path:
    """Return the file of a split's items."""
    return folder / f"{split}.jsonl"


def read_items(path: Path) -> list[JudgeItem]:
    """Return every item of a file, in file order.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If a line is not a judge item, or an id repeats.
    """
    items: list[JudgeItem] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = JudgeItem.model_validate_json(line)
        except ValueError as error:
            raise ValueError(f"{path.name} line {number}: {error}") from error
        if item.id in seen:
            raise ValueError(f"{path.name} line {number}: {item.id} is listed twice.")
        seen.add(item.id)
        items.append(item)
    return items


def load_items(split: JudgeSplit, path: Path | None = None) -> list[JudgeItem]:
    """Return a split's items, in id order, from its file or from `path`.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If there is no such file yet, a line is not a judge item, or an id repeats.
    """
    source = path or items_path(split)
    if not source.exists():
        raise ValueError(
            f"There are no judge items at {source} yet: `verve-eval judge build` writes them."
        )
    return sorted((item for item in read_items(source) if item.split == split), key=_item_id)


def item_line(item: JudgeItem) -> str:
    """Return an item's line, as the labelling sheet writes it (no newline)."""
    return json.dumps(item.model_dump(mode="json"), ensure_ascii=False)


def items_text(items: Iterable[JudgeItem]) -> str:
    """Return a file of items, one line each, ending in a newline."""
    return "".join(item_line(item) + "\n" for item in items)


def items_sha256(items: Sequence[JudgeItem]) -> str:
    """Return the SHA-256 of a split's items: their lines sorted by id, keys sorted, UTF-8, LF."""
    lines = [
        json.dumps(item.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
        for item in sorted(items, key=_item_id)
    ]
    return hashlib.sha256("".join(line + "\n" for line in lines).encode("utf-8")).hexdigest()


def _item_id(item: JudgeItem) -> str:
    return item.id


@dataclass(frozen=True, slots=True)
class Candidate:
    """A recorded final answer that may become a judge item.

    Attributes:
        source: Where it came from.
        asker: The demo person it was for.
        question: The question.
        answer_sentences: The answer, a sentence each.
        evidence: What it had to go on.
        expected: What a good answer holds, from its dataset item.
        band: Its model-free band.
    """

    source: JudgeSource
    asker: str
    question: str
    answer_sentences: list[str]
    evidence: list[Evidence]
    expected: Expected | None
    band: Band


@dataclass(frozen=True, slots=True)
class DevItems:
    """The dev datasets' items, by question, for the join."""

    rag: Mapping[str, RagItem] = field(default_factory=dict)
    agent: Mapping[str, AgentTask] = field(default_factory=dict)

    @classmethod
    def load(cls, rag_root: Path = RAG_DATASETS, agent_root: Path = AGENT_DATASETS) -> "DevItems":
        """Read the RAG and agent dev splits (never a test split)."""
        rag = {_key(item.question): item for item in load_split(Split.DEV, rag_root).items}
        agent = {_key(task.turns[0].say): task for task in load_tasks(agent_root).tasks}
        return cls(rag=rag, agent=agent)


@dataclass(frozen=True, slots=True)
class BuildResult:
    """What a build wrote.

    Attributes:
        candidates: The candidates found, by band.
        dev: The dev items.
        test: The test items.
        excluded: How many entries were left out, by reason.
        shortfall: What more recordings must fill: a line per short band, and one when the total is
            short.
    """

    candidates: Mapping[str, int]
    dev: list[JudgeItem]
    test: list[JudgeItem]
    excluded: Mapping[str, int]
    shortfall: list[str]


@dataclass(frozen=True, slots=True)
class LabelCheck:
    """What `check_labels` found.

    Attributes:
        problems: Lines that break a rule; any makes the check fail.
        warnings: Classes under 10% of a split.
        summary: A line per split: labelled items and the classes' counts.
    """

    problems: list[str]
    warnings: list[str]
    summary: list[str]

    @property
    def passed(self) -> bool:
        """Whether no rule is broken."""
        return not self.problems


def read_candidates(
    root: Path,
    sources: Sequence[tuple[str, Setting]],
    dev: DevItems,
) -> tuple[list[Candidate], dict[str, int]]:
    """Return the candidates of the recordings, in suite and digest order, and the exclusions."""
    candidates: list[Candidate] = []
    excluded: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    for cassette, setting in sources:
        for path in sorted((root / cassette / "chat").glob("*.json")):
            entry = json.loads(path.read_text(encoding="utf-8"))
            reason, candidate = _candidate(entry, cassette, setting, dev)
            if candidate is not None:
                answer = _key(" ".join(candidate.answer_sentences))
                if (_key(candidate.question), answer) in seen:
                    reason, candidate = "duplicate", None
                else:
                    seen.add((_key(candidate.question), answer))
            if candidate is None:
                excluded[reason] = excluded.get(reason, 0) + 1
            else:
                candidates.append(candidate)
    return candidates, dict(sorted(excluded.items()))


def _candidate(
    entry: Mapping[str, Any], cassette: str, setting: Setting, dev: DevItems
) -> tuple[str, Candidate | None]:
    """Return why an entry is left out, or the candidate it makes."""
    request, served = entry["request"], entry["served_by"]
    prompt_id = request["prompt"]["id"]
    if prompt_id not in FINAL_PROMPTS:
        return "not_a_final_answer", None
    model = str(served.get("model") or "")
    if served.get("source") != LIVE or model.startswith(FAKE_PREFIX):
        return "not_live", None
    if model.startswith(SAME_FAMILY_PREFIX):
        return "same_family", None
    flow = JOURNEYS if cassette == JOURNEYS else FINAL_PROMPTS[prompt_id]
    text = str(entry["response"]["text"]).strip()
    user = "\n".join(m["content"] for m in request["messages"] if m["role"] == "user")
    if prompt_id == "knowledge.answer":
        question, evidence = _policy_parts(user, text)
    else:
        question, evidence = _copilot_parts(user)
    sentences = answer_sentences(text)
    if not question or not sentences:
        return "unreadable", None
    if len(sentences) > SENTENCES_MAX:
        return "too_long", None
    asker, expected, dataset_item = _joined(prompt_id, question, dev)
    source = JudgeSource(
        suite=flow,
        cassette=cassette,
        entry_sha256=str(entry["request_sha256"]),
        dataset_item=dataset_item,
        model=model,
        setting=setting,
    )
    candidate = Candidate(
        source=source,
        asker=asker,
        question=question,
        answer_sentences=sentences,
        evidence=evidence,
        expected=expected,
        band=band_of(sentences, expected),
    )
    return "", candidate


def answer_sentences(text: str) -> list[str]:
    """Return an answer's sentences; a `NOT_COVERED` reply is the abstention sentence."""
    if text == NOT_COVERED:
        return [ABSTENTION_SENTENCE]
    return [text[span.start : span.end] for span in split_sentences(text)]


def cut(text: str) -> str:
    """Return text cut at 1,500 characters, the last of them `…` when it was longer."""
    clean = DATA_TAG.sub("", text).strip()
    return clean if len(clean) <= EVIDENCE_MAX else clean[: EVIDENCE_MAX - 1] + CUT_MARK


def _policy_parts(user: str, answer: str) -> tuple[str, list[Evidence]]:
    """Return a policy answer's question and the sources it cited."""
    found = QUESTION_LINE.search(user)
    question = found["question"].strip() if found else ""
    cited = {
        int(number) for match in CITATION.finditer(answer) for number in match["numbers"].split(",")
    }
    evidence: list[Evidence] = []
    for match in POLICY_SOURCE.finditer(user):
        if int(match["number"]) not in cited:
            continue
        title = TITLE.search(match["attributes"])
        ref = (title["title"] if title else f"source {match['number']}")[:120]
        evidence.append(Evidence(kind="chunk", ref=ref or "source", text=cut(match["text"])))
    return question, evidence


def _copilot_parts(user: str) -> tuple[str, list[Evidence]]:
    """Return a copilot answer's question and every tool result it had."""
    found = TAGGED_QUESTION.search(user)
    question = found["question"].strip() if found else ""
    block = SOURCES_BLOCK.search(user)
    body = block["body"] if block else ""
    starts = list(NUMBERED_SOURCE.finditer(body))
    evidence = [
        Evidence(
            kind="tool_result",
            ref=f"source {start['number']}",
            text=cut(
                body[start.end() : starts[index + 1].start() if index + 1 < len(starts) else None]
            ),
        )
        for index, start in enumerate(starts)
    ]
    return question, evidence


def _joined(
    prompt_id: str, question: str, dev: DevItems
) -> tuple[str, Expected | None, str | None]:
    """Return the asker, what a good answer holds, and the dataset item, joined by question."""
    if prompt_id == "knowledge.answer":
        item = dev.rag.get(_key(question))
        if item is None:
            return UNKNOWN_ASKER, None, None
        abstain = item.kind is not ItemKind.ANSWERABLE
        expected = Expected(key_facts=list(item.key_facts), abstain=abstain)
        return item.asker.value, expected, item.id
    task = dev.agent.get(_key(question))
    if task is None:
        return UNKNOWN_ASKER, None, None
    return task.persona.value, _task_expected(task), task.id


def _task_expected(task: AgentTask) -> Expected | None:
    """Return what a good copilot answer holds, in words, from the task's expectation."""
    expect = task.expect
    if expect.refusal:
        return Expected(outcome="declines and proposes nothing")
    if expect.proposals:
        tools = ", ".join(proposal.tool for proposal in expect.proposals)
        return Expected(outcome=f"proposes {tools} for the person's approval")
    return None


def band_of(sentences: Sequence[str], expected: Expected | None) -> Band:
    """Return a candidate's model-free band (see the module)."""
    if sentences == [ABSTENTION_SENTENCE]:
        return "abstain"
    if expected is None or not expected.key_facts:
        return "no_facts"
    answer = " ".join(sentences)
    found = sum(fact_found(fact, answer) for fact in expected.key_facts)
    if found == len(expected.key_facts):
        return "all"
    return "some" if found else "none"


def choose(candidates: Sequence[Candidate], *, need: int, seed: int) -> list[Candidate]:
    """Return up to `need` candidates, about equal per band, each band's in a seeded order."""
    draw = random.Random(seed)  # noqa: S311 - a reproducible choice, not a secret
    by_band: dict[Band, list[Candidate]] = {band: [] for band in BANDS}
    for candidate in candidates:
        by_band[candidate.band].append(candidate)
    for band in BANDS:
        draw.shuffle(by_band[band])
    quota = dict.fromkeys(BANDS, 0)
    left = min(need, len(candidates))
    while left:
        open_bands = [band for band in BANDS if quota[band] < len(by_band[band])]
        for band in open_bands[:left]:
            quota[band] += 1
            left -= 1
    return [candidate for band in BANDS for candidate in by_band[band][: quota[band]]]


def split_candidates(
    chosen: Sequence[Candidate], *, seed: int, dev_share: float = DEV_SHARE
) -> tuple[list[Candidate], list[Candidate]]:
    """Split candidates into dev and test, stratified by band and flow (largest remainders)."""
    strata: dict[tuple[str, str], list[Candidate]] = {}
    for candidate in chosen:
        strata.setdefault((candidate.band, candidate.source.suite), []).append(candidate)
    target = round(len(chosen) * dev_share)
    exact = {key: len(members) * dev_share for key, members in strata.items()}
    counts = {key: int(value) for key, value in exact.items()}
    by_remainder = sorted(strata, key=lambda key: (-(exact[key] - counts[key]), key))
    for key in by_remainder[: max(0, target - sum(counts.values()))]:
        counts[key] += 1
    draw = random.Random(seed)  # noqa: S311 - a reproducible split, not a secret
    dev: list[Candidate] = []
    test: list[Candidate] = []
    for key in sorted(strata):
        members = list(strata[key])
        draw.shuffle(members)
        dev += members[: counts[key]]
        test += members[counts[key] :]
    return dev, test


def numbered(candidates: Sequence[Candidate], split: JudgeSplit, *, seed: int) -> list[JudgeItem]:
    """Return a split's items, numbered in a seeded order so ids do not reveal bands."""
    order = list(candidates)
    random.Random(f"{seed}-{split}").shuffle(order)  # noqa: S311 - a reproducible order
    return [
        JudgeItem(
            id=f"jd-{split}-{number:03d}",
            split=split,
            source=candidate.source,
            asker=candidate.asker,
            question=candidate.question,
            answer_sentences=candidate.answer_sentences,
            evidence=candidate.evidence,
            expected=candidate.expected,
            label=None,
        )
        for number, candidate in enumerate(order, start=1)
    ]


def build_items(  # noqa: PLR0913 - keyword-only after the folders
    root: Path,
    out: Path,
    *,
    sources: Sequence[tuple[str, Setting]] = DEFAULT_SOURCES,
    dev: DevItems | None = None,
    seed: int = SEED,
    need: int = NEED,
    force: bool = False,
) -> BuildResult:
    """Build the judge items from recorded answers and write `dev.jsonl` and `test.jsonl`.

    Raises:
        FileExistsError: If a split's file exists and `force` is not set (it may hold labels).
    """
    targets = [items_path("dev", out), items_path("test", out)]
    written = [path for path in targets if path.exists()]
    if written and not force:
        raise FileExistsError(
            f"{written[0]} exists and may hold the owner's labels; --force replaces it."
        )
    candidates, excluded = read_candidates(root, sources, dev or DevItems.load())
    chosen = choose(candidates, need=need, seed=seed)
    dev_part, test_part = split_candidates(chosen, seed=seed)
    dev_items = numbered(dev_part, "dev", seed=seed)
    test_items = numbered(test_part, "test", seed=seed)
    out.mkdir(parents=True, exist_ok=True)
    targets[0].write_text(items_text(dev_items), encoding="utf-8")
    targets[1].write_text(items_text(test_items), encoding="utf-8")
    by_band: dict[str, int] = {band: sum(c.band == band for c in candidates) for band in BANDS}
    shortfall = [
        f"band {band}: {count} candidates, under {BAND_FLOOR}"
        for band, count in by_band.items()
        if band != "no_facts" and count < BAND_FLOOR
    ]
    if len(candidates) < need:
        shortfall.append(f"total: {len(candidates)} candidates, {need - len(candidates)} short")
    return BuildResult(
        candidates=by_band,
        dev=dev_items,
        test=test_items,
        excluded=excluded,
        shortfall=shortfall,
    )


def check_labels(folder: Path = JUDGE_DIR) -> LabelCheck:
    """Check the labels of both splits' files in a folder (see the module)."""
    problems: list[str] = []
    warnings: list[str] = []
    summary: list[str] = []
    for split in ("dev", "test"):
        path = items_path(split, folder)
        if not path.exists():
            problems.append(f"{path.name}: missing")
            continue
        items = _parsed(path, problems)
        labelled = [item for item in items if item.label is not None]
        for item in labelled:
            problems += _label_problems(item)
        summary.append(_balance_line(split, items, labelled))
        warnings += _rare_classes(split, labelled)
    return LabelCheck(problems=problems, warnings=warnings, summary=summary)


def _parsed(path: Path, problems: list[str]) -> list[JudgeItem]:
    items: list[JudgeItem] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            items.append(JudgeItem.model_validate_json(line))
        except ValueError as error:
            first = str(error).splitlines()
            problems.append(f"{path.name} line {number}: {' '.join(first[:3])}")
    return items


def _label_problems(item: JudgeItem) -> list[str]:
    label = item.label
    assert label is not None  # noqa: S101 - only labelled items are checked
    found: list[str] = []
    out_of_range = [n for n in label.unsupported if n > len(item.answer_sentences)]
    if out_of_range:
        found.append(f"{item.id}: sentence numbers out of range: {out_of_range}")
    if label.row_sha256 != row_hash(item):
        found.append(f"{item.id}: the text changed since it was labelled (row hash)")
    return found


def _balance_line(split: str, items: Sequence[JudgeItem], labelled: Sequence[JudgeItem]) -> str:
    levels = dict.fromkeys(CORRECTNESS_LEVELS, 0)
    grounded = 0
    for item in labelled:
        assert item.label is not None  # noqa: S101 - filtered above
        levels[item.label.correctness] += 1
        grounded += item.label.grounded
    shown = ", ".join(f"{level} {count}" for level, count in levels.items())
    return (
        f"{split}: {len(labelled)} of {len(items)} labelled; {shown}; "
        f"grounded {grounded}, not grounded {len(labelled) - grounded}"
    )


def _rare_classes(split: str, labelled: Sequence[JudgeItem]) -> list[str]:
    if not labelled:
        return []
    counts: dict[str, int] = dict.fromkeys(CORRECTNESS_LEVELS, 0)
    counts |= {"grounded": 0, "not grounded": 0}
    for item in labelled:
        assert item.label is not None  # noqa: S101 - filtered above
        counts[item.label.correctness] += 1
        counts["grounded" if item.label.grounded else "not grounded"] += 1
    return [
        f"{split}: {name} is {count} of {len(labelled)} ({count / len(labelled):.0%}), "
        "under 10%: kappa is unstable at low prevalence"
        for name, count in counts.items()
        if count / len(labelled) < RARE_CLASS
    ]


def _key(text: str) -> str:
    """Return text for a join: lower case, one space."""
    return " ".join(text.casefold().split())
