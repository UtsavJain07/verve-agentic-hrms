"""The fake provider's vectors and scores: deterministic, and following the words texts share."""

import hashlib
import math
import struct
from typing import Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from verve.ai.llm.providers.fake_vectors import (
    DIMENSIONS,
    STOPWORDS,
    FakeEmbedder,
    FakeReranker,
    content_words,
    hash_vector,
    lexical_score,
    stem,
    stems,
)
from verve.ai.llm.registry import FAKE_EMBED_MODEL, FAKE_RERANK_MODEL, ModelSpec, Operation

SENTENCE: Final = "Unused sick leave can be carried forward."
# The SHA-256 of these vectors as little-endian float32: the same on every platform and run.
# Any change to the features, the hash, the weights or the rounding changes them, and with them
# every vector the tests and the recordings made with the fake provider rely on.
GOLDEN_VECTORS: Final = {
    SENTENCE: "bb2d58b1e3edcddae5953c1555a773f4e23c59e32750260e1d810cb4a239dff5",
    "Leave policy (v2, effective 1 April 2026) > Sick leave\n\nThe employee gets 12 days.": (
        "c4c42bd4ada3ead6d730dbb7fc70dc15a43e3476a479c02ba20bd1d3abe72fa5"
    ),
}


def cosine(first: list[float], second: list[float]) -> float:
    return math.fsum(a * b for a, b in zip(first, second, strict=True))


def vector_sha256(vector: list[float]) -> str:
    return hashlib.sha256(struct.pack(f"<{DIMENSIONS}f", *vector)).hexdigest()


@pytest.mark.parametrize("text", list(GOLDEN_VECTORS))
def test_a_vector_is_the_same_on_every_platform_and_run(text: str) -> None:
    vector = hash_vector(text)

    assert vector_sha256(vector) == GOLDEN_VECTORS[text]
    assert hash_vector(text) == vector


@given(st.text(max_size=300))
def test_every_vector_has_384_float32_values_of_length_one(text: str) -> None:
    vector = hash_vector(text)

    assert len(vector) == DIMENSIONS
    assert math.isclose(math.hypot(*vector), 1.0, rel_tol=1e-6)
    assert list(struct.unpack("<384f", struct.pack("<384f", *vector))) == vector


@pytest.mark.parametrize("text", ["", "   ", "the and of", "?!", "Can you tell me if it is?"])
def test_a_text_without_content_words_is_the_first_unit_vector(text: str) -> None:
    assert hash_vector(text) == [1.0] + [0.0] * (DIMENSIONS - 1)


def test_similarity_follows_the_words_texts_share() -> None:
    question = hash_vector("Can I carry forward unused sick leave?")
    passage = hash_vector("Unused sick leave can be carried forward up to 30 days.")
    other = hash_vector("Salaries are paid on the last working day of the month.")

    assert cosine(question, passage) > cosine(question, other)
    assert cosine(question, question) == pytest.approx(1.0)


def test_forms_of_one_word_make_one_feature() -> None:
    assert hash_vector("carried forward leaves") == hash_vector("carry forward leave")
    assert hash_vector("Policies") == hash_vector("policy")


def test_content_words_are_lower_case_without_stopwords() -> None:
    assert content_words("The Leave policy: Sick leave is 12 days, isn't it?") == [
        "leave",
        "policy",
        "sick",
        "leave",
        "12",
        "days",
    ]
    assert {"the", "is", "they", "them", "their", "don", "t"} <= STOPWORDS


@pytest.mark.parametrize(
    ("word", "stemmed"),
    [
        # Plurals and verb forms of one word meet.
        ("leave", "leav"),
        ("leaves", "leav"),
        ("leaving", "leav"),
        ("carry", "carry"),
        ("carried", "carry"),
        ("carries", "carry"),
        ("carrying", "carry"),
        ("policies", "policy"),
        ("approve", "approv"),
        ("approved", "approv"),
        ("days", "day"),
        ("holidays", "holiday"),
        ("taxes", "tax"),
        ("meetings", "meet"),
        ("submitted", "submit"),
        ("running", "run"),
        ("travelled", "travel"),
        ("travelling", "travel"),
        ("cancelled", "cancel"),
        ("exceeded", "exceed"),
        ("needed", "need"),
        # Endings that belong to the word stay.
        ("class", "class"),
        ("classes", "class"),
        ("status", "status"),
        ("basis", "basis"),
        ("employee", "employee"),
        ("employees", "employee"),
        ("called", "call"),
        ("passed", "pass"),
        ("exceed", "exceed"),
        # Short words are kept whole.
        ("bus", "bus"),
        ("yes", "yes"),
        ("add", "add"),
        ("12", "12"),
    ],
)
def test_endings_are_stripped_crudely(word: str, stemmed: str) -> None:
    assert stem(word) == stemmed


def test_stems_are_a_texts_content_words_cut_down() -> None:
    assert stems("What does the manager handbook say about calibration huddles?") == {
        "manager",
        "handbook",
        "calibration",
        "huddl",
    }


def test_a_lexical_score_is_the_share_of_the_querys_words_a_passage_holds() -> None:
    query = "Can I carry forward unused sick leave?"

    assert lexical_score(query, SENTENCE) == 1.0
    assert lexical_score(query, "Sick leave is twelve days a year.") == 0.4
    assert lexical_score(query, "Salaries are paid monthly.") == 0.0
    assert lexical_score("the and of", SENTENCE) == 0.0


@given(st.text(max_size=120), st.text(max_size=300))
def test_a_lexical_score_lies_between_zero_and_one(query: str, passage: str) -> None:
    assert 0.0 <= lexical_score(query, passage) <= 1.0


async def test_the_providers_answer_one_value_per_text_in_order() -> None:
    vectors = await FakeEmbedder().embed(FAKE_EMBED_MODEL, [SENTENCE, ""], timeout=1.0)
    scores = await FakeReranker().rerank(
        FAKE_RERANK_MODEL, "sick leave", ["Sick leave is 12 days.", "Pay day"], timeout=1.0
    )

    assert vectors.vectors == [hash_vector(SENTENCE), hash_vector("")]
    assert scores.scores == [1.0, 0.0]


async def test_the_fake_embedder_refuses_a_model_of_another_length() -> None:
    wide = ModelSpec(id="wide", provider="fake", operation=Operation.EMBED, dimensions=768)

    with pytest.raises(ValueError, match="384 dimensions"):
        await FakeEmbedder().embed(wide, [SENTENCE], timeout=1.0)
