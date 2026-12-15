"""Recordings kept in files: what is written, what is found, which recording wins, and tidying."""

import json
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

import pytest

from verve.ai.llm import cassettes as cassette_files
from verve.ai.llm.cassettes import (
    CHAT_FIELDS,
    MISS_DIFF_LINES,
    MISS_LINE_CHARACTERS,
    SCORE_FIELDS,
    VECTOR_FIELDS,
    CassetteConflict,
    CassetteFormatError,
    ChatRecording,
    EmptyCassetteStore,
    FileCassetteStore,
    ScoreLine,
    VectorLine,
    answered_by,
    canonical_sha256,
    chat_request,
    embed_request,
    fake_is_missing,
    rerank_request,
    resolve,
    text_sha256,
    tidy,
)
from verve.ai.llm.types import (
    BudgetClass,
    EmbedKind,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
    ToolCall,
    Usage,
)
from verve.core.config import LlmMode, RecordSource

EMBED_MODEL: Final = "@cf/baai/bge-small-en-v1.5:cls"
RERANK_MODEL: Final = "@cf/baai/bge-reranker-base"
SUITE: Final = "rag-dev"
LIVE: Final = RecordSource.LIVE
FAKE: Final = RecordSource.FAKE
QUESTION: Final = "Represent this sentence for searching relevant passages: Sick leave?"
PASSAGE: Final = "Sick leave is twelve days a year."
OTHER_HOST_SPOOL: Final = "{operation}.0a1b2c3d.4242.jsonl"


class DayTicker:
    """A ticker that tells a chosen day."""

    def __init__(self, day: date) -> None:
        self.day = day

    def monotonic(self) -> float:
        return 0.0

    def utc_day(self) -> date:
        return self.day

    async def sleep(self, seconds: float) -> None:
        del seconds


def store(root: Path, suite: str = SUITE, **options: object) -> FileCassetteStore:
    return FileCassetteStore(root, suite, **options)  # type: ignore[arg-type]


def vector(first: float) -> list[float]:
    return [first] + [0.0] * 383


def chat(
    content: str = "How many sick days a year?", *, system: str = "Answer from the passages."
) -> dict[str, object]:
    request = LLMRequest(
        purpose=Purpose.ANSWER,
        tier=Tier.STRONG,
        prompt=PromptRef(id="knowledge.answer", version=1, variables={"question": content}),
        budget_class=BudgetClass.INTERACTIVE,
    )
    messages = (
        Message(role=MessageRole.SYSTEM, content=system),
        Message(role=MessageRole.USER, content=content),
    )
    return chat_request(request, prompt_sha256="0" * 64, messages=messages)


def recording(
    text: str = "Twelve days [1].",
    source: RecordSource = FAKE,
    bad_tool_calls: tuple[str, ...] = (),
) -> ChatRecording:
    return ChatRecording(
        text=text,
        deltas=(text,),
        tool_calls=(ToolCall(id="call-1", name="search_policies", args={"query": "sick"}),),
        finish_reason="stop",
        usage=Usage(input_tokens=40, output_tokens=6),
        provider="fake",
        model="fake/extractive-v1",
        source=source,
        bad_tool_calls=bad_tool_calls,
    )


def vector_line(text: str, first: float, source: RecordSource) -> VectorLine:
    return VectorLine(
        request_sha256=canonical_sha256(embed_request(EMBED_MODEL, EmbedKind.QUERY, text)),
        model=EMBED_MODEL,
        kind=EmbedKind.QUERY,
        text_sha256=text_sha256(text),
        vector=tuple(vector(first)),
        source=source,
    )


def score_line(passage: str, score: float, source: RecordSource) -> ScoreLine:
    return ScoreLine(
        request_sha256=canonical_sha256(rerank_request(RERANK_MODEL, "sick leave", passage)),
        model=RERANK_MODEL,
        query_sha256=text_sha256("sick leave"),
        passage_sha256=text_sha256(passage),
        score_raw=score,
        source=source,
    )


def write_spool(root: Path, operation: str, lines: list[VectorLine] | list[ScoreLine]) -> Path:
    """Append lines to a spool as another recording process would."""
    path = root / SUITE / "spool" / OTHER_HOST_SPOOL.format(operation=operation)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        for line in lines:
            file.write(json.dumps(line.as_json(), sort_keys=True) + "\n")
    return path


def spool_lines(root: Path, operation: str, suite: str = SUITE) -> list[dict[str, object]]:
    return [
        json.loads(text)
        for path in sorted((root / suite / "spool").glob(f"{operation}.*.jsonl"))
        for text in path.read_text(encoding="utf-8").splitlines()
    ]


# Vectors and scores.


def test_a_vector_comes_back_as_the_float32_values_recorded(tmp_path: Path) -> None:
    store(tmp_path).put_vectors(
        EMBED_MODEL, EmbedKind.QUERY, [QUESTION], [vector(0.1)], source=FAKE
    )

    found = store(tmp_path).get_vectors(EMBED_MODEL, EmbedKind.QUERY, [QUESTION, PASSAGE])

    expected = struct.unpack("<f", struct.pack("<f", 0.1))[0]
    assert found[0] is not None
    assert found[0][0] == expected
    assert found[1] is None


def test_a_vector_is_found_only_under_its_model_and_kind(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    cassettes.put_vectors(EMBED_MODEL, EmbedKind.QUERY, [PASSAGE], [vector(1.0)], source=FAKE)

    assert cassettes.get_vectors(EMBED_MODEL, EmbedKind.DOCUMENT, [PASSAGE]) == [None]
    assert cassettes.get_vectors("fake/hash-384-v1", EmbedKind.QUERY, [PASSAGE]) == [None]


def test_a_score_comes_back_exactly_as_recorded(tmp_path: Path) -> None:
    raw = 3.141592653589793
    store(tmp_path).put_scores(
        RERANK_MODEL, "sick leave", [PASSAGE, "Pay day"], [raw, -7.25], source=LIVE
    )

    assert store(tmp_path).get_scores(RERANK_MODEL, "sick leave", [PASSAGE, "Pay day", "x"]) == [
        raw,
        -7.25,
        None,
    ]
    assert store(tmp_path).get_scores(RERANK_MODEL, "Sick leave", [PASSAGE]) == [None]


def test_a_lookup_of_lines_says_who_answered_each_recording(tmp_path: Path) -> None:
    write_spool(tmp_path, "embed", [vector_line(QUESTION, 0.5, LIVE), vector_line("a", 0.25, FAKE)])
    write_spool(tmp_path, "rerank", [score_line(PASSAGE, 2.0, FAKE)])
    cassettes = store(tmp_path)

    vectors = cassettes.find_vectors(EMBED_MODEL, EmbedKind.QUERY, [QUESTION, "a", "b"])
    scores = cassettes.find_scores(RERANK_MODEL, "sick leave", [PASSAGE, "Pay day"])

    assert [None if line is None else (line.vector[0], line.source) for line in vectors] == [
        (0.5, LIVE),
        (0.25, FAKE),
        None,
    ]
    assert [None if line is None else (line.score_raw, line.source) for line in scores] == [
        (2.0, FAKE),
        None,
    ]
    assert EmptyCassetteStore().find_vectors(EMBED_MODEL, EmbedKind.QUERY, ["a"]) == [None]
    assert EmptyCassetteStore().find_scores(RERANK_MODEL, "q", ["p", "r"]) == [None, None]


@pytest.mark.parametrize(
    ("sources", "answered"),
    [
        (set(), None),
        ({LIVE}, LIVE),
        ({FAKE}, FAKE),
        ({LIVE, FAKE}, FAKE),
    ],
)
def test_a_call_that_any_fake_recording_answered_counts_as_answered_by_the_fake_source(
    sources: set[RecordSource], answered: RecordSource | None
) -> None:
    assert answered_by(sources) is answered


def test_a_line_holds_digests_and_values_never_the_text(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    cassettes.put_vectors(EMBED_MODEL, EmbedKind.QUERY, [QUESTION], [vector(0.5)], source=FAKE)
    cassettes.put_scores(RERANK_MODEL, "sick leave", [PASSAGE], [1.5], source=FAKE)

    (embed,) = spool_lines(tmp_path, "embed")
    (rerank,) = spool_lines(tmp_path, "rerank")

    assert set(embed) == VECTOR_FIELDS
    assert set(rerank) == SCORE_FIELDS
    assert embed["request_sha256"] == canonical_sha256(
        embed_request(EMBED_MODEL, EmbedKind.QUERY, QUESTION)
    )
    assert embed["text_sha256"] == text_sha256(QUESTION)
    assert rerank["passage_sha256"] == text_sha256(PASSAGE)
    written = "".join(path.read_text() for path in (tmp_path / SUITE).rglob("*.jsonl"))
    assert "Sick leave" not in written
    assert "sick leave" not in written


def test_values_that_cannot_be_recorded_are_refused(tmp_path: Path) -> None:
    cassettes = store(tmp_path)

    with pytest.raises(ValueError, match="vectors were given"):
        cassettes.put_vectors(EMBED_MODEL, EmbedKind.QUERY, ["a", "b"], [vector(1.0)], source=FAKE)
    with pytest.raises(ValueError, match="finite"):
        cassettes.put_vectors(
            EMBED_MODEL, EmbedKind.QUERY, ["a"], [vector(float("nan"))], source=FAKE
        )
    with pytest.raises(ValueError, match="at least one value"):
        cassettes.put_vectors(EMBED_MODEL, EmbedKind.QUERY, ["a"], [[]], source=FAKE)
    with pytest.raises(ValueError, match="finite"):
        cassettes.put_scores(RERANK_MODEL, "q", ["p"], [float("inf")], source=FAKE)
    with pytest.raises(ValueError, match="scores were given"):
        cassettes.put_scores(RERANK_MODEL, "q", ["p"], [], source=FAKE)
    assert not (tmp_path / SUITE).exists()


# Which suites are read, and which is written.


def test_lookups_read_the_suite_then_the_corpus_and_writes_stay_in_the_suite(
    tmp_path: Path,
) -> None:
    corpus = store(tmp_path, "corpus")
    corpus.put_vectors(EMBED_MODEL, EmbedKind.DOCUMENT, [PASSAGE], [vector(1.0)], source=LIVE)
    corpus.put_vectors(EMBED_MODEL, EmbedKind.DOCUMENT, ["Pay day"], [vector(2.0)], source=LIVE)
    cassettes = store(tmp_path)
    cassettes.put_vectors(EMBED_MODEL, EmbedKind.DOCUMENT, [PASSAGE], [vector(3.0)], source=LIVE)

    found = cassettes.get_vectors(EMBED_MODEL, EmbedKind.DOCUMENT, [PASSAGE, "Pay day"])

    assert cassettes.read_suites == (SUITE, "corpus")
    assert [value[0] if value else None for value in found] == [3.0, 2.0]
    assert len(spool_lines(tmp_path, "embed", "corpus")) == 2


def test_a_store_reads_only_the_suites_it_is_given(tmp_path: Path) -> None:
    store(tmp_path, "corpus").put_scores(RERANK_MODEL, "q", ["p"], [1.0], source=LIVE)

    alone = store(tmp_path, read_suites=[SUITE])

    assert alone.read_suites == (SUITE,)
    assert alone.get_scores(RERANK_MODEL, "q", ["p"]) == [None]


@pytest.mark.parametrize("suite", ["", "Rag-dev", "rag_dev", "../rag", "rag/dev", "-rag", "rag-"])
def test_a_suite_name_that_is_not_lower_case_words_is_refused(tmp_path: Path, suite: str) -> None:
    with pytest.raises(ValueError, match="not a suite name"):
        store(tmp_path, suite)
    with pytest.raises(ValueError, match="not a suite name"):
        store(tmp_path, read_suites=[SUITE, suite])
    with pytest.raises(ValueError, match="not a suite name"):
        tidy(tmp_path, suite)


def test_lines_another_process_appends_are_found_on_the_next_miss(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    assert cassettes.get_vectors(EMBED_MODEL, EmbedKind.QUERY, ["a"]) == [None]

    write_spool(tmp_path, "embed", [vector_line("a", 4.0, FAKE)])
    found = cassettes.get_vectors(EMBED_MODEL, EmbedKind.QUERY, ["a"])

    assert found[0] is not None
    assert found[0][0] == 4.0


def test_threads_of_one_process_share_its_spool_without_losing_a_line(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    texts = [f"text {number}" for number in range(40)]

    def put(text: str) -> None:
        cassettes.put_vectors(EMBED_MODEL, EmbedKind.QUERY, [text], [vector(1.0)], source=FAKE)

    threads = [threading.Thread(target=put, args=(text,)) for text in texts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(list((tmp_path / SUITE / "spool").iterdir())) == 1
    assert len(spool_lines(tmp_path, "embed")) == len(texts)
    assert None not in store(tmp_path).get_vectors(EMBED_MODEL, EmbedKind.QUERY, texts)


# Which recording stands for a request.


@pytest.mark.parametrize(
    ("older", "newer", "standing"),
    [
        (None, [], None),
        ((1.0, LIVE), [], 1.0),
        (None, [(1.0, FAKE), (2.0, FAKE)], 2.0),
        ((1.0, FAKE), [(2.0, FAKE)], 2.0),
        ((1.0, LIVE), [(2.0, FAKE)], 1.0),
        ((1.0, FAKE), [(2.0, LIVE)], 2.0),
        ((1.0, LIVE), [(1.0, LIVE)], 1.0),
        ((1.0, LIVE), [(2.0, FAKE), (1.0, LIVE)], 1.0),
        (None, [(1.0, LIVE), (2.0, FAKE)], 1.0),
        (None, [(2.0, FAKE), (1.0, LIVE), (1.0, LIVE)], 1.0),
    ],
)
def test_live_recordings_outrank_fake_ones_and_newer_outrank_older(
    older: tuple[float, RecordSource] | None,
    newer: list[tuple[float, RecordSource]],
    standing: float | None,
) -> None:
    older_line = None if older is None else score_line(PASSAGE, *older)
    newer_lines = [score_line(PASSAGE, *item) for item in newer]

    found = resolve(older_line, newer_lines)

    assert (None if found is None else found.score_raw) == standing


def test_live_recordings_that_disagree_are_a_conflict() -> None:
    with pytest.raises(CassetteConflict, match="disagree"):
        resolve(None, [score_line(PASSAGE, 1.0, LIVE), score_line(PASSAGE, 1.5, LIVE)])
    with pytest.raises(CassetteConflict, match="disagree"):
        resolve(score_line(PASSAGE, 1.0, LIVE), [score_line(PASSAGE, 1.5, LIVE)])


def test_a_lookup_refuses_a_conflict_in_the_spools(tmp_path: Path) -> None:
    write_spool(
        tmp_path, "rerank", [score_line(PASSAGE, 1.0, LIVE), score_line(PASSAGE, 2.0, LIVE)]
    )

    with pytest.raises(CassetteConflict):
        store(tmp_path).get_scores(RERANK_MODEL, "sick leave", [PASSAGE])


def test_a_store_writes_a_line_only_when_it_changes_what_stands(tmp_path: Path) -> None:
    cassettes = store(tmp_path)

    def put(score: float, source: RecordSource) -> None:
        cassettes.put_scores(RERANK_MODEL, "sick leave", [PASSAGE], [score], source=source)

    put(1.0, FAKE)
    put(1.0, FAKE)
    put(2.0, FAKE)
    put(3.0, LIVE)
    put(3.0, LIVE)
    put(4.0, FAKE)
    put(5.0, LIVE)

    written = [(line["score_raw"], line["source"]) for line in spool_lines(tmp_path, "rerank")]
    assert written == [(1.0, "fake"), (2.0, "fake"), (3.0, "live")]
    assert cassettes.get_scores(RERANK_MODEL, "sick leave", [PASSAGE]) == [3.0]


def test_one_call_records_a_repeated_text_once(tmp_path: Path) -> None:
    store(tmp_path).put_vectors(
        EMBED_MODEL, EmbedKind.QUERY, ["a", "a"], [vector(1.0), vector(1.0)], source=FAKE
    )

    assert len(spool_lines(tmp_path, "embed")) == 1


# Chat recordings.


def test_a_chat_recording_is_a_reviewable_file_named_after_its_request(tmp_path: Path) -> None:
    cassettes = store(tmp_path, ticker=DayTicker(date(2026, 12, 13)))
    request = chat()

    cassettes.put_chat(request, recording())

    path = tmp_path / SUITE / "chat" / f"{canonical_sha256(request)}.json"
    text = path.read_text(encoding="utf-8")
    document = json.loads(text)
    assert set(document) == CHAT_FIELDS
    assert document["format"] == 1
    assert document["operation"] == "chat"
    assert document["request"] == request
    assert document["recorded_on"] == "2026-12-13"
    assert document["served_by"] == {
        "provider": "fake",
        "model": "fake/extractive-v1",
        "source": "fake",
    }
    assert document["response"]["usage"] == {"input_tokens": 40, "output_tokens": 6}
    assert text == json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert store(tmp_path).get_chat(request) == recording()
    assert store(tmp_path).get_chat(chat("Pay day?")) is None
    assert [item.name for item in (tmp_path / SUITE / "chat").iterdir()] == [path.name]


BAD_CALL: Final = (
    "tool call validation failed: parameters for tool search_policies did not match schema"
)


def test_a_chat_recording_keeps_its_bad_tool_calls_only_when_it_has_some(
    tmp_path: Path,
) -> None:
    plain, repaired = chat(), chat("Pay day?")
    cassettes = store(tmp_path)

    cassettes.put_chat(plain, recording())
    cassettes.put_chat(repaired, recording(bad_tool_calls=(BAD_CALL,)))

    folder = tmp_path / SUITE / "chat"
    plain_file = json.loads((folder / f"{canonical_sha256(plain)}.json").read_text())
    repaired_file = json.loads((folder / f"{canonical_sha256(repaired)}.json").read_text())
    assert set(plain_file["response"]) == {
        "text",
        "deltas",
        "tool_calls",
        "finish_reason",
        "usage",
    }
    assert repaired_file["response"]["bad_tool_calls"] == [BAD_CALL]
    assert store(tmp_path).get_chat(plain) == recording()
    assert store(tmp_path).get_chat(repaired) == recording(bad_tool_calls=(BAD_CALL,))


def test_bad_tool_calls_never_change_the_digest_a_recording_is_found_by(tmp_path: Path) -> None:
    request = chat()
    store(tmp_path, "rag-dev").put_chat(request, recording())
    store(tmp_path, "agent-dev").put_chat(request, recording(bad_tool_calls=(BAD_CALL,)))

    names = {path.name for path in tmp_path.glob("*/chat/*.json")}

    assert names == {f"{canonical_sha256(request)}.json"}


def test_a_chat_file_written_before_bad_tool_calls_were_kept_reads_with_none(
    tmp_path: Path,
) -> None:
    request = chat()
    path = tmp_path / SUITE / "chat" / f"{canonical_sha256(request)}.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "format": 1,
                "request_sha256": canonical_sha256(request),
                "operation": "chat",
                "request": request,
                "response": {
                    "text": "Twelve days [1].",
                    "deltas": ["Twelve days [1]."],
                    "tool_calls": [],
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 40, "output_tokens": 6},
                },
                "served_by": {"provider": "fake", "model": "fake/extractive-v1", "source": "fake"},
                "recorded_on": "2026-11-02",
            }
        )
    )

    found = store(tmp_path).get_chat(request)

    assert found is not None
    assert (found.text, found.bad_tool_calls) == ("Twelve days [1].", ())


@pytest.mark.parametrize(
    "bad_tool_calls",
    [BAD_CALL, [], [BAD_CALL, 7], None],
    ids=["a text", "an empty list", "a list with a number", "null"],
)
def test_bad_tool_calls_that_are_not_a_list_of_texts_are_refused(
    tmp_path: Path, bad_tool_calls: object
) -> None:
    request = chat()
    cassettes = store(tmp_path)
    cassettes.put_chat(request, recording(bad_tool_calls=(BAD_CALL,)))
    path = tmp_path / SUITE / "chat" / f"{canonical_sha256(request)}.json"
    document = json.loads(path.read_text())
    document["response"]["bad_tool_calls"] = bad_tool_calls
    path.write_text(json.dumps(document))

    with pytest.raises(CassetteFormatError, match="bad tool calls are not a non-empty list"):
        cassettes.get_chat(request)


def test_the_same_chat_recording_is_not_written_again(tmp_path: Path) -> None:
    request = chat()
    store(tmp_path, ticker=DayTicker(date(2026, 12, 13))).put_chat(request, recording())

    store(tmp_path, ticker=DayTicker(date(2026, 12, 14))).put_chat(request, recording())

    path = tmp_path / SUITE / "chat" / f"{canonical_sha256(request)}.json"
    assert json.loads(path.read_text())["recorded_on"] == "2026-12-13"


def test_a_live_chat_recording_is_never_written_over(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    request = chat()

    cassettes.put_chat(request, recording("Fake answer.", FAKE))
    cassettes.put_chat(request, recording("Live answer.", LIVE))
    cassettes.put_chat(request, recording("Another fake answer.", FAKE))
    cassettes.put_chat(request, recording("Another live answer.", LIVE))

    assert cassettes.get_chat(request) == recording("Live answer.", LIVE)


def test_a_chat_call_is_found_in_the_corpus_after_the_suite(tmp_path: Path) -> None:
    store(tmp_path, "corpus").put_chat(chat(), recording("From the corpus."))

    assert store(tmp_path).get_chat(chat()) == recording("From the corpus.")


def test_a_chat_file_that_does_not_follow_the_format_is_refused(tmp_path: Path) -> None:
    request = chat()
    cassettes = store(tmp_path)
    cassettes.put_chat(request, recording())
    path = tmp_path / SUITE / "chat" / f"{canonical_sha256(request)}.json"
    document = json.loads(path.read_text())

    path.write_text(json.dumps({**document, "api_key": "x"}))
    with pytest.raises(CassetteFormatError, match="unknown fields"):
        cassettes.get_chat(request)

    path.write_text(json.dumps({**document, "request_sha256": "1" * 64}))
    with pytest.raises(CassetteFormatError, match="another request"):
        cassettes.get_chat(request)

    path.write_text("{")
    with pytest.raises(CassetteFormatError, match="not valid JSON"):
        cassettes.get_chat(request)


def test_a_chat_miss_shows_the_lines_that_differ_from_the_nearest_recording(
    tmp_path: Path,
) -> None:
    cassettes = store(tmp_path)
    cassettes.put_chat(chat("How many sick days a year?"), recording())
    cassettes.put_chat(chat("When is pay day?"), recording())
    system = "Answer from the passages.\nCite every claim.\nSay so when they do not answer."
    cassettes.put_chat(chat("How many sick days a year?", system=system), recording())
    changed = system.replace("Cite every claim.", "Cite each claim.")

    miss = cassettes.chat_miss(chat("How many sick days a year?", system=changed))

    assert miss.operation == "chat"
    assert miss.request_sha256 == canonical_sha256(
        chat("How many sick days a year?", system=changed)
    )
    assert "in the suite rag-dev" in miss.detail
    assert '-        "Cite every claim.",' in miss.detail
    assert '+        "Cite each claim.",' in miss.detail
    assert "pay day" not in miss.detail


def test_a_chat_miss_without_a_recording_of_its_prompt_says_so(tmp_path: Path) -> None:
    other = chat().copy()
    other["prompt"] = {"id": "knowledge.rewrite", "version": 1, "sha256": "0" * 64}
    store(tmp_path).put_chat(other, recording())

    miss = store(tmp_path).chat_miss(chat())

    assert "No recording of prompt knowledge.answer for purpose answer" in miss.detail
    assert "rag-dev, corpus" in miss.detail


def test_a_chat_miss_diff_is_cut_short(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    recorded = "\n".join(f"line {number} " + "x" * 300 for number in range(100))
    requested = "\n".join(f"line {number} " + "y" * 300 for number in range(100))
    cassettes.put_chat(chat(system=recorded), recording())

    diff = cassettes.chat_miss(chat(system=requested)).detail.split("\n", 1)[1]

    assert len(diff.splitlines()) == MISS_DIFF_LINES
    assert max(len(line) for line in diff.splitlines()) == MISS_LINE_CHARACTERS


# Re-recording live over the fake recordings.


@dataclass(frozen=True)
class Kept:
    """One operation's recordings, put and looked up alike: a vector, a score or a chat call.

    The value recorded is a number: the vector's first value, the score, or the answer's text.
    """

    operation: str
    put: Callable[[FileCassetteStore, float, RecordSource], None]
    get: Callable[[FileCassetteStore], float | None]


def put_vector(cassettes: FileCassetteStore, value: float, source: RecordSource) -> None:
    cassettes.put_vectors(EMBED_MODEL, EmbedKind.QUERY, [QUESTION], [vector(value)], source=source)


def get_vector(cassettes: FileCassetteStore) -> float | None:
    (found,) = cassettes.get_vectors(EMBED_MODEL, EmbedKind.QUERY, [QUESTION])
    return None if found is None else found[0]


def put_score(cassettes: FileCassetteStore, value: float, source: RecordSource) -> None:
    cassettes.put_scores(RERANK_MODEL, "sick leave", [PASSAGE], [value], source=source)


def get_score(cassettes: FileCassetteStore) -> float | None:
    (found,) = cassettes.get_scores(RERANK_MODEL, "sick leave", [PASSAGE])
    return found


def put_answer(cassettes: FileCassetteStore, value: float, source: RecordSource) -> None:
    cassettes.put_chat(chat(), recording(str(value), source))


def get_answer(cassettes: FileCassetteStore) -> float | None:
    found = cassettes.get_chat(chat())
    return None if found is None else float(found.text)


KEPT: Final = [
    Kept("embed", put_vector, get_vector),
    Kept("rerank", put_score, get_score),
    Kept("chat", put_answer, get_answer),
]
KEPT_IDS: Final = [kept.operation for kept in KEPT]


def recorder(
    root: Path, mode: LlmMode, source: RecordSource, suite: str = SUITE
) -> FileCassetteStore:
    """A store as the gateway builds it: the mode, and the source that answers what is missing."""
    return FileCassetteStore(root, suite, source=source, mode=mode)


@pytest.mark.parametrize("mode", [None, *LlmMode])
@pytest.mark.parametrize("source", [None, *RecordSource])
def test_only_replaying_and_recording_from_live_models_passes_over_fake_recordings(
    mode: LlmMode | None, source: RecordSource | None
) -> None:
    expected = mode is LlmMode.REPLAY_OR_RECORD and source is LIVE

    assert fake_is_missing(mode, source) is expected
    assert FileCassetteStore(Path("unused"), SUITE, source=source, mode=mode).live_only is expected


@pytest.mark.parametrize("kept", KEPT, ids=KEPT_IDS)
def test_re_recording_live_misses_a_fake_recording_and_records_over_it(
    tmp_path: Path, kept: Kept
) -> None:
    kept.put(recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, FAKE), 1.0, FAKE)
    live = recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, LIVE)

    assert kept.get(live) is None
    kept.put(live, 2.0, LIVE)

    assert kept.get(live) == 2.0
    assert kept.get(recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, LIVE)) == 2.0
    assert kept.get(recorder(tmp_path, LlmMode.REPLAY, LIVE)) == 2.0


@pytest.mark.parametrize("kept", KEPT, ids=KEPT_IDS)
def test_re_recording_live_replays_a_live_recording(tmp_path: Path, kept: Kept) -> None:
    kept.put(recorder(tmp_path, LlmMode.RECORD, LIVE), 1.0, LIVE)
    live = recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, LIVE)

    assert kept.get(live) == 1.0
    kept.put(live, 2.0, LIVE)
    assert kept.get(recorder(tmp_path, LlmMode.REPLAY, LIVE)) == 1.0


@pytest.mark.parametrize("kept", KEPT, ids=KEPT_IDS)
@pytest.mark.parametrize("recorded", [LIVE, FAKE])
def test_recording_from_the_fake_source_replays_any_recording(
    tmp_path: Path, kept: Kept, recorded: RecordSource
) -> None:
    kept.put(recorder(tmp_path, LlmMode.RECORD, recorded), 1.0, recorded)
    fake = recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, FAKE)

    assert kept.get(fake) == 1.0
    if recorded is LIVE:
        kept.put(fake, 2.0, FAKE)
        assert kept.get(fake) == 1.0


@pytest.mark.parametrize("kept", KEPT, ids=KEPT_IDS)
@pytest.mark.parametrize("source", [LIVE, FAKE])
def test_a_strict_replay_answers_from_any_recording(
    tmp_path: Path, kept: Kept, source: RecordSource
) -> None:
    kept.put(recorder(tmp_path, LlmMode.RECORD, FAKE), 1.0, FAKE)

    assert kept.get(recorder(tmp_path, LlmMode.REPLAY, source)) == 1.0


@pytest.mark.parametrize("kept", KEPT, ids=KEPT_IDS)
def test_re_recording_live_finds_a_live_recording_in_the_corpus_past_a_fake_one(
    tmp_path: Path, kept: Kept
) -> None:
    kept.put(recorder(tmp_path, LlmMode.RECORD, FAKE), 1.0, FAKE)
    kept.put(recorder(tmp_path, LlmMode.RECORD, LIVE, suite="corpus"), 3.0, LIVE)

    assert kept.get(recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, LIVE)) == 3.0
    assert kept.get(recorder(tmp_path, LlmMode.REPLAY, LIVE)) == 1.0


def test_re_recording_live_finds_what_another_process_recorded_live_meanwhile(
    tmp_path: Path,
) -> None:
    put_score(recorder(tmp_path, LlmMode.RECORD, FAKE), 1.0, FAKE)
    live = recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, LIVE)
    assert get_score(live) is None

    write_spool(tmp_path, "rerank", [score_line(PASSAGE, 2.0, LIVE)])

    assert get_score(live) == 2.0


def test_a_live_chat_recording_replaces_a_fake_file_through_a_renamed_temporary_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = chat()
    path = tmp_path / SUITE / "chat" / f"{canonical_sha256(request)}.json"
    store(tmp_path, ticker=DayTicker(date(2026, 12, 13))).put_chat(request, recording("1.0"))
    written: list[Path] = []
    write = cassette_files._write_atomically

    def spy(target: Path, text: str) -> None:
        written.append(target)
        write(target, text)

    monkeypatch.setattr("verve.ai.llm.cassettes._write_atomically", spy)
    live = FileCassetteStore(
        tmp_path,
        SUITE,
        source=LIVE,
        mode=LlmMode.REPLAY_OR_RECORD,
        ticker=DayTicker(date(2026, 12, 14)),
    )

    live.put_chat(request, recording("2.0", LIVE))

    assert written == [path]
    assert [item.name for item in path.parent.iterdir()] == [path.name]
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["served_by"]["source"] == "live"
    assert document["recorded_on"] == "2026-12-14"
    assert live.get_chat(request) == recording("2.0", LIVE)


# Tidying.


def test_tidy_merges_the_spools_into_sorted_files(tmp_path: Path) -> None:
    cassettes = store(tmp_path)
    texts = [f"text {number}" for number in range(5)]
    cassettes.put_vectors(
        EMBED_MODEL, EmbedKind.QUERY, texts, [vector(float(n)) for n in range(5)], source=FAKE
    )
    cassettes.put_scores(RERANK_MODEL, "sick leave", [PASSAGE], [0.5], source=FAKE)
    write_spool(tmp_path, "embed", [vector_line("text 0", 9.0, LIVE)])
    (tmp_path / SUITE / "chat").mkdir()
    leftover = tmp_path / SUITE / "chat" / ".abc.json.4242.tmp"
    leftover.write_text("{")

    result = tidy(tmp_path, SUITE)

    assert (result.suite, result.vectors, result.scores, result.spools) == (SUITE, 5, 1, 3)
    assert not (tmp_path / SUITE / "spool").exists()
    assert not leftover.exists()
    lines = (tmp_path / SUITE / "embed.jsonl").read_text().splitlines()
    digests = [json.loads(line)["request_sha256"] for line in lines]
    assert digests == sorted(digests)
    found = store(tmp_path).get_vectors(EMBED_MODEL, EmbedKind.QUERY, texts)
    assert [value[0] if value else None for value in found] == [9.0, 1.0, 2.0, 3.0, 4.0]


def test_tidy_keeps_the_live_recording_over_a_newer_fake_one(tmp_path: Path) -> None:
    write_spool(tmp_path, "rerank", [score_line(PASSAGE, 1.0, LIVE)])
    tidy(tmp_path, SUITE)
    write_spool(tmp_path, "rerank", [score_line(PASSAGE, 2.0, FAKE)])

    tidy(tmp_path, SUITE)

    assert store(tmp_path).get_scores(RERANK_MODEL, "sick leave", [PASSAGE]) == [1.0]


def test_tidy_twice_changes_nothing(tmp_path: Path) -> None:
    store(tmp_path).put_scores(RERANK_MODEL, "q", ["a", "b"], [1.0, 2.0], source=FAKE)
    tidy(tmp_path, SUITE)
    first = (tmp_path / SUITE / "rerank.jsonl").read_bytes()

    result = tidy(tmp_path, SUITE)

    assert (tmp_path / SUITE / "rerank.jsonl").read_bytes() == first
    assert result.spools == 0
    assert not (tmp_path / SUITE / "embed.jsonl").exists()


@pytest.mark.parametrize("operation", ["embed", "rerank"])
def test_tidy_puts_a_live_recording_in_place_of_a_fake_one(tmp_path: Path, operation: str) -> None:
    kept = KEPT[KEPT_IDS.index(operation)]
    kept.put(recorder(tmp_path, LlmMode.RECORD, FAKE), 1.0, FAKE)
    tidy(tmp_path, SUITE)
    kept.put(recorder(tmp_path, LlmMode.REPLAY_OR_RECORD, LIVE), 2.0, LIVE)

    result = tidy(tmp_path, SUITE)

    assert result.spools == 1
    lines = (tmp_path / SUITE / f"{operation}.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["source"] == "live"
    assert kept.get(recorder(tmp_path, LlmMode.REPLAY, LIVE)) == 2.0


def test_tidy_refuses_a_live_recording_that_disagrees_with_the_live_one_it_holds(
    tmp_path: Path,
) -> None:
    write_spool(tmp_path, "rerank", [score_line(PASSAGE, 1.0, LIVE)])
    tidy(tmp_path, SUITE)
    sorted_before = (tmp_path / SUITE / "rerank.jsonl").read_bytes()
    spool = write_spool(tmp_path, "rerank", [score_line(PASSAGE, 2.0, LIVE)])

    with pytest.raises(CassetteConflict, match="disagree"):
        tidy(tmp_path, SUITE)

    assert (tmp_path / SUITE / "rerank.jsonl").read_bytes() == sorted_before
    assert spool.exists()


def test_tidy_refuses_a_conflict_and_changes_nothing(tmp_path: Path) -> None:
    spool = write_spool(
        tmp_path, "rerank", [score_line(PASSAGE, 1.0, LIVE), score_line(PASSAGE, 2.0, LIVE)]
    )
    before = spool.read_bytes()

    with pytest.raises(CassetteConflict):
        tidy(tmp_path, SUITE)

    assert spool.read_bytes() == before
    assert not (tmp_path / SUITE / "rerank.jsonl").exists()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda line: {**line, "text": "Sick leave"}, "unknown fields"),
        (lambda line: {k: v for k, v in line.items() if k != "source"}, "lacks"),
        (lambda line: {**line, "vector_f32le": "not base64!"}, "not base64"),
        (lambda line: {**line, "vector_f32le": "AAAAAAA="}, "whole float32"),
        (lambda line: {**line, "vector_f32le": "AACAfw=="}, "finite"),
        (lambda line: {**line, "kind": "sentence"}, "kind is not one of"),
        (lambda line: {**line, "source": "recorded"}, "source is not one of"),
        (lambda line: {**line, "text_sha256": "ABC"}, "lower-case hex"),
    ],
)
def test_a_line_that_does_not_follow_the_format_is_refused_with_its_place(
    tmp_path: Path, change: object, message: str
) -> None:
    line = change(vector_line("a", 1.0, FAKE).as_json())  # type: ignore[operator]
    folder = tmp_path / SUITE
    folder.mkdir()
    (folder / "embed.jsonl").write_text("\n" + json.dumps(line) + "\n")

    with pytest.raises(CassetteFormatError, match=rf"embed\.jsonl, line 2: .*{message}"):
        tidy(tmp_path, SUITE)
    with pytest.raises(CassetteFormatError, match=message):
        store(tmp_path).get_vectors(EMBED_MODEL, EmbedKind.QUERY, ["a"])


def test_a_score_that_is_not_a_finite_number_is_refused() -> None:
    line = score_line(PASSAGE, 1.0, FAKE).as_json()

    for raw in ("1.0", True, None, float("nan")):
        with pytest.raises(CassetteFormatError, match="score_raw"):
            ScoreLine.from_json({**line, "score_raw": raw})
    assert ScoreLine.from_json({**line, "score_raw": 2}).score_raw == 2.0
