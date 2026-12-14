"""The committed recordings follow the cassette format, and nothing else rides along.

Every chat file parses, has only the listed fields, is named after the digest of its own request,
and names a prompt file whose version and SHA-256 it matches; every `embed.jsonl` and `rerank.jsonl`
line parses with only its listed fields, in strictly increasing digest order. Spools and the
temporary files of an interrupted write are not committed (`.gitignore`), so they are skipped.
The checks run on the committed suites and, to show they find what they should, on suites
written here into a temporary folder.
"""

import datetime as dt
import hashlib
import itertools
import json
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, Final

import pytest

from verve.ai.llm.cassettes import (
    CHAT,
    EMBED,
    RERANK,
    SPOOL_FOLDER,
    CassetteFormatError,
    ChatRecording,
    FileCassetteStore,
    RecordedLine,
    ScoreLine,
    VectorLine,
    canonical_sha256,
    chat_files,
    read_chat_file,
    read_lines,
    sorted_file,
    tidy,
)
from verve.ai.llm.types import EmbedKind, Usage
from verve.core.config import RecordSource

REPOSITORY: Final = Path(__file__).resolve().parents[3]
CASSETTES: Final = REPOSITORY / "evals" / "cassettes"
PROMPTS: Final = REPOSITORY / "backend" / "src" / "verve" / "ai" / "prompts"
CHAT_REQUEST_FIELDS: Final = frozenset(
    {
        "format",
        "op",
        "purpose",
        "tier",
        "model",
        "prompt",
        "messages",
        "tools",
        "response_schema",
        "temperature",
        "max_output_tokens",
    }
)
PROMPT_FIELDS: Final = frozenset({"id", "version", "sha256"})
MESSAGE_FIELDS: Final = frozenset({"role", "content"})
FRONT_MATTER_VERSION: Final = re.compile(r"^version:\s*(\d+)\s*$", re.MULTILINE)
SUITE_FILES: Final = frozenset({f"{EMBED}.jsonl", f"{RERANK}.jsonl", CHAT, SPOOL_FOLDER})


def suite_problems(folder: Path, prompts: Path) -> list[str]:
    """Return what in a suite's folder does not follow the cassette format."""
    problems = [
        f"{folder.name}/{path.name} is not part of a suite"
        for path in sorted(folder.iterdir())
        if path.name not in SUITE_FILES
    ]
    for path in chat_files(folder):
        problems += [
            f"{folder.name}/{CHAT}/{path.name}: {issue}" for issue in chat_problems(path, prompts)
        ]
    leftovers = sorted(path.name for path in (folder / CHAT).glob("*") if path.suffix != ".json")
    problems += [
        f"{folder.name}/{CHAT}/{name} is not a recording"
        for name in leftovers
        if not (name.startswith(".") and name.endswith(".tmp"))
    ]
    problems += line_problems(sorted_file(folder, EMBED), VectorLine.from_json)
    problems += line_problems(sorted_file(folder, RERANK), ScoreLine.from_json)
    return problems


def chat_problems(path: Path, prompts: Path) -> list[str]:
    """Return what in one chat recording does not follow the format."""
    problems = text_problems(path)
    if problems:
        return problems
    try:
        recorded = read_chat_file(path)
    except (CassetteFormatError, ValueError) as error:
        return [str(error)]
    request = recorded.request
    problems = []
    if set(request) != CHAT_REQUEST_FIELDS:
        problems.append(f"its request has the fields {sorted(request)}")
        return problems
    if canonical_sha256(request) != path.stem:
        problems.append("its request does not hash to its name")
    if request["format"] != 1 or request["op"] != CHAT:
        problems.append("its request is not a chat request of format 1")
    messages = request["messages"]
    if not isinstance(messages, list) or any(
        not isinstance(message, dict) or set(message) != MESSAGE_FIELDS for message in messages
    ):
        problems.append("its messages are not role and content only")
    problems += prompt_problems(request["prompt"], prompts)
    try:
        dt.date.fromisoformat(recorded.recorded_on)
    except ValueError:
        problems.append("recorded_on is not a date")
    return problems


def prompt_problems(prompt: object, prompts: Path) -> list[str]:
    """Return how a recorded request's prompt differs from the prompt file it names."""
    if not isinstance(prompt, dict) or set(prompt) != PROMPT_FIELDS:
        return ["its prompt is not an id, a version and a SHA-256"]
    path = prompts / f"{prompt['id']}.md"
    if not path.is_file():
        return [f"its prompt {prompt['id']} has no file"]
    data = path.read_bytes()
    problems = []
    if hashlib.sha256(data).hexdigest() != prompt["sha256"]:
        problems.append(f"its prompt {prompt['id']} changed since it was recorded")
    version = FRONT_MATTER_VERSION.search(data.decode("utf-8"))
    if version is None or int(version.group(1)) != prompt["version"]:
        problems.append(f"its prompt {prompt['id']} is not at version {prompt['version']}")
    return problems


def line_problems(path: Path, parse: Callable[[Mapping[str, Any]], RecordedLine]) -> list[str]:
    """Return what in a JSONL file of recordings does not follow the format."""
    if not path.exists():
        return []
    problems = text_problems(path)
    if problems:
        return problems
    try:
        digests = [line.request_sha256 for line in read_lines(path, parse)]
    except (CassetteFormatError, ValueError) as error:
        return [f"{path.parent.name}/{path.name}: {error}"]
    if any(first >= second for first, second in itertools.pairwise(digests)):
        problems.append(
            f"{path.parent.name}/{path.name} is not in strictly increasing digest order"
        )
    return problems


def text_problems(path: Path) -> list[str]:
    """Return what in a file's text breaks the rules: UTF-8, LF line ends, a final newline."""
    data = path.read_bytes()
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{path.name} is not UTF-8"]
    if b"\r" in data:
        return [f"{path.name} has CR line ends"]
    if data and not data.endswith(b"\n"):
        return [f"{path.name} does not end with a newline"]
    return []


def committed_suites() -> Iterator[Path]:
    if CASSETTES.is_dir():
        yield from sorted(path for path in CASSETTES.iterdir() if path.is_dir())


def test_the_committed_suites_follow_the_format() -> None:
    problems = [issue for folder in committed_suites() for issue in suite_problems(folder, PROMPTS)]

    assert problems == []


# The checks themselves, on suites written here.


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    folder = tmp_path / "prompts"
    folder.mkdir()
    (folder / "knowledge.answer.md").write_text(
        "---\nid: knowledge.answer\nversion: 1\ntier: strong\n---\n[system]\nAnswer.\n",
        encoding="utf-8",
    )
    return folder


def prompt_digest(prompts: Path) -> str:
    return hashlib.sha256((prompts / "knowledge.answer.md").read_bytes()).hexdigest()


def chat_request(
    prompts: Path, *, question: str = "How many casual leave days a year?"
) -> dict[str, Any]:
    return {
        "format": 1,
        "op": CHAT,
        "purpose": "answer",
        "tier": "strong",
        "model": None,
        "prompt": {"id": "knowledge.answer", "version": 1, "sha256": prompt_digest(prompts)},
        "messages": [
            {"role": "system", "content": "Answer."},
            {"role": "user", "content": question},
        ],
        "tools": [],
        "response_schema": None,
        "temperature": 0.0,
        "max_output_tokens": 600,
    }


RECORDING: Final = ChatRecording(
    text="Twelve days [1].",
    deltas=("Twelve days [1].",),
    tool_calls=(),
    finish_reason="stop",
    usage=Usage(input_tokens=120, output_tokens=5),
    provider="fake",
    model="fake/chat-v1",
    source=RecordSource.FAKE,
)


@pytest.fixture
def suite(tmp_path: Path, prompts: Path) -> Path:
    """A suite recorded through the store, then tidied, as `make cassettes` leaves one."""
    root = tmp_path / "cassettes"
    store = FileCassetteStore(root, "rag-dev", source=RecordSource.FAKE)
    store.put_chat(chat_request(prompts), RECORDING)
    texts = ["Casual leave is 12 days a year.", "Sick leave is 12 days a year.", "Earned leave."]
    store.put_vectors(
        "fake/hash-384-v1",
        EmbedKind.DOCUMENT,
        texts,
        [[0.5] * 384, [0.25] * 384, [0.125] * 384],
        source=RecordSource.FAKE,
    )
    store.put_scores(
        "fake/lexical-v1", "casual leave", texts, [0.9, 0.4, 0.1], source=RecordSource.FAKE
    )
    tidy(root, "rag-dev")
    return root / "rag-dev"


def test_a_tidied_suite_passes(suite: Path, prompts: Path) -> None:
    assert suite_problems(suite, prompts) == []


def test_an_extra_field_in_a_chat_file_is_found(suite: Path, prompts: Path) -> None:
    path = chat_files(suite)[0]
    document = json.loads(path.read_text(encoding="utf-8"))
    document["comment"] = "kept by hand"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

    assert any("unknown fields ['comment']" in issue for issue in suite_problems(suite, prompts))


def test_an_extra_field_in_a_request_is_found(suite: Path, prompts: Path) -> None:
    path = chat_files(suite)[0]
    document = json.loads(path.read_text(encoding="utf-8"))
    document["request"]["comment"] = "kept by hand"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

    assert any("its request has the fields" in issue for issue in suite_problems(suite, prompts))


def test_a_request_edited_after_recording_is_found(suite: Path, prompts: Path) -> None:
    path = chat_files(suite)[0]
    document = json.loads(path.read_text(encoding="utf-8"))
    document["request"]["temperature"] = 0.5
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

    assert any("does not hash to its name" in issue for issue in suite_problems(suite, prompts))


def test_a_changed_prompt_is_found(suite: Path, prompts: Path) -> None:
    (prompts / "knowledge.answer.md").write_text(
        "---\nid: knowledge.answer\nversion: 1\ntier: strong\n---\n[system]\nAnswer briefly.\n",
        encoding="utf-8",
    )

    assert any("changed since it was recorded" in issue for issue in suite_problems(suite, prompts))


def test_a_prompt_at_another_version_is_found(suite: Path, prompts: Path) -> None:
    path = prompts / "knowledge.answer.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("version: 1", "version: 2"), encoding="utf-8"
    )

    problems = suite_problems(suite, prompts)

    assert any("is not at version 1" in issue for issue in problems)


def test_a_missing_prompt_is_found(suite: Path, prompts: Path) -> None:
    (prompts / "knowledge.answer.md").unlink()

    assert any("has no file" in issue for issue in suite_problems(suite, prompts))


def test_lines_out_of_order_are_found(suite: Path, prompts: Path) -> None:
    path = sorted_file(suite, EMBED)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(reversed(lines)) + "\n", encoding="utf-8")

    assert any("strictly increasing" in issue for issue in suite_problems(suite, prompts))


def test_a_repeated_line_is_found(suite: Path, prompts: Path) -> None:
    path = sorted_file(suite, RERANK)
    first = path.read_text(encoding="utf-8").splitlines()[0]
    path.write_text(path.read_text(encoding="utf-8") + first + "\n", encoding="utf-8")

    assert any("strictly increasing" in issue for issue in suite_problems(suite, prompts))


def test_an_extra_field_in_a_line_is_found(suite: Path, prompts: Path) -> None:
    path = sorted_file(suite, RERANK)
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    lines[0]["comment"] = "kept by hand"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")

    assert any("unknown fields" in issue for issue in suite_problems(suite, prompts))


def test_a_missing_final_newline_is_found(suite: Path, prompts: Path) -> None:
    path = sorted_file(suite, EMBED)
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")

    assert any("does not end with a newline" in issue for issue in suite_problems(suite, prompts))


def test_a_stray_file_is_found(suite: Path, prompts: Path) -> None:
    (suite / "notes.txt").write_text("recorded on a train\n", encoding="utf-8")

    assert suite_problems(suite, prompts) == ["rag-dev/notes.txt is not part of a suite"]


def test_spools_and_interrupted_writes_are_not_checked(suite: Path, prompts: Path) -> None:
    (suite / SPOOL_FOLDER).mkdir(exist_ok=True)
    (suite / SPOOL_FOLDER / "embed.0a1b2c3d.41.jsonl").write_text("not json\n", encoding="utf-8")
    (suite / CHAT / ".0123.tmp").write_text("{", encoding="utf-8")

    assert suite_problems(suite, prompts) == []
