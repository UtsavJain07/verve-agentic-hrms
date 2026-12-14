r"""The fake provider's vectors and scores: stand-ins for the embedding and rerank models.

`FakeEmbedder` (`fake/hash-384-v1`) hashes a text's content words and pairs of neighbouring
content words into 384 dimensions, so the cosine similarity of two vectors follows the words their
texts share. `FakeReranker` (`fake/lexical-v1`) scores a passage by the share of the query's
content words it holds. Both give the same numbers on every platform and every run: no model, no
randomness, no clock, and no `hash()`, which changes between processes.

A text's content words are its lower-cased `\w+` words without the stopwords, each cut down to a
stem by a few crude rules, so "carried", "carries" and "carry" count as one word:

1. `ies` and `ied` become `y` (`policies`, `carried`).
2. A plural `s` goes, and `es` after `s`, `x`, `z`, `ch` or `sh` (`days`, `taxes`), but not the
   `s` of `ss`, `us` or `is` (`class`, `status`, `basis`).
3. Then `ing` and `ed` go, but not the `ed` of `eed` (`exceed`), and a doubled last consonant left
   behind becomes single (`submitted`, `running`), except `l`, `s` and `z` (`called`).
4. Then a last `e` goes, but not the `e` of `ee` (`leave` and `leaves` both become `leav`, while
   `employee` stays).
5. Then a final `ll` becomes `l` in a word of more than four letters (`travelled`, `cancel`).

A rule applies only when at least three letters stay, and words of three letters or fewer are kept
whole. Each step runs once, in this order.

While recording with the fake source, the fake provider stands in for the live models, so its
recordings sit where the live ones will: `FakeEmbedder` leaves out bge's instruction prefix of a
question (its words would pull every question towards every other), and `FakeReranker` answers the
logit of its score for a reranker whose raw scores go through a sigmoid, so the transformed score is
the lexical one.
"""

import hashlib
import math
import re
import struct
from collections import Counter
from collections.abc import Sequence
from functools import lru_cache
from itertools import pairwise
from typing import Final

from verve.ai.llm.embeddings import QUERY_PREFIX
from verve.ai.llm.providers.base import ProviderScores, ProviderVectors
from verve.ai.llm.registry import ModelSpec, ScoreTransform

DIMENSIONS: Final = 384
HASH_PERSON: Final = b"verve-fake-emb1"
HASH_BYTES: Final = 8
# The bit of a feature's hash that gives its sign, apart from the bits that pick its dimension.
SIGN_BIT: Final = 9
WORD: Final = re.compile(r"\w+")
# The largest logit `FakeReranker` answers, for scores of exactly 0 and 1: its sigmoid is 0 or 1
# to within 1e-17.
LOGIT_LIMIT: Final = 40.0
# Words too common to tell passages apart: articles, pronouns, auxiliary and modal verbs, question
# words, and the pieces `\w+` leaves of contractions (`don't` is `don` and `t`). No gendered
# pronoun belongs here: the documents speak of people by name or as "the employee".
STOPWORDS: Final = frozenset(
    {
        "a", "able", "about", "after", "again", "all", "also", "am", "an", "and", "any", "are",
        "aren", "as", "at", "be", "because", "been", "before", "being", "both", "but", "by",
        "can", "could", "couldn", "d", "did", "didn", "do", "does", "doesn", "doing", "don",
        "done", "during", "each", "etc", "every", "few", "for", "from", "get", "gets",
        "getting", "got", "had", "has", "hasn", "have", "haven", "having", "here", "how", "i",
        "if", "in", "into", "is", "isn", "it", "its", "just", "know", "ll", "m", "many", "may",
        "me", "might", "more", "most", "much", "must", "my", "need", "no", "nor", "not", "now",
        "of", "often", "on", "once", "only", "or", "other", "our", "ours", "per", "please", "re",
        "s", "same", "say", "says", "shall", "should", "shouldn", "so", "some", "such", "t",
        "tell", "than", "that", "the", "their", "theirs", "them", "then", "there", "these",
        "they", "this", "those", "through", "to", "too", "up", "us", "ve", "very", "want",
        "was", "wasn", "we", "were", "weren", "what", "when", "where", "whether", "which",
        "while", "who", "whom", "whose", "why", "will", "with", "won", "would", "wouldn", "you",
        "your", "yours",
    }
)  # fmt: skip
# A rule of the stemmer applies only when at least this many letters stay.
MIN_STEM: Final = 3
# Endings after which `es` is a plural's, as in `taxes`; otherwise only the `s` goes (`leaves`).
SIBILANT_ENDINGS: Final = ("s", "x", "z", "ch", "sh")
# Endings whose `s` is part of the word: `class`, `status`, `basis`.
KEPT_S_ENDINGS: Final = ("ss", "us", "is")
# Doubled consonants that stay doubled when an ending goes: `called`, `passed`, `buzzed`.
KEPT_DOUBLES: Final = frozenset("lsz")
VOWELS: Final = frozenset("aeiouy")
# A word longer than this loses one `l` of a final `ll`: `travell` and `install` become `travel`
# and `instal`, while `call` and `bill` stay.
SHORT_LL_WORD: Final = 4
# Stems and hash slots are asked for again and again (every passage repeats words).
STEM_CACHE_SIZE: Final = 65_536
SLOT_CACHE_SIZE: Final = 262_144


def content_words(text: str) -> list[str]:
    """Return a text's words, lower-cased and in order, without the stopwords."""
    return [word for word in WORD.findall(text.lower()) if word not in STOPWORDS]


@lru_cache(maxsize=STEM_CACHE_SIZE)
def stem(word: str) -> str:
    """Return a word cut down by the crude rules of the module docstring.

    Args:
        word: A lower-case word.

    Returns:
        Its stem; the word itself when no rule applies.
    """
    if len(word) <= MIN_STEM:
        return word
    for ending in ("ies", "ied"):
        if word.endswith(ending) and len(word) - len(ending) >= MIN_STEM:
            return word.removesuffix(ending) + "y"
    word = _without_plural(word)
    word = _without_verb_ending(word)
    word = _without_final_e(word)
    return _with_single_final_l(word)


def stems(text: str) -> set[str]:
    """Return the stems of a text's content words."""
    return {stem(word) for word in content_words(text)}


def lexical_score(query: str, passage: str) -> float:
    """Return the share of the query's content words that the passage holds, from 0 to 1."""
    wanted = stems(query)
    if not wanted:
        return 0.0
    return len(wanted & stems(passage)) / len(wanted)


def logit(score: float) -> float:
    """Return the logit of a score in [0, 1], within `LOGIT_LIMIT` at either end."""
    if score <= 0.0:
        return -LOGIT_LIMIT
    if score >= 1.0:
        return LOGIT_LIMIT
    return max(-LOGIT_LIMIT, min(LOGIT_LIMIT, math.log(score / (1.0 - score))))


def hash_vector(text: str) -> list[float]:
    """Return the fake embedding of a text: 384 floats of length one.

    Each content word (as its stem) and each pair of neighbouring content words is a feature,
    hashed to a dimension and a sign and weighted `1 + ln(1 + count)`. A text without content
    words gets the first unit vector. The values are rounded to float32, as a provider's are.
    """
    vector = [0.0] * DIMENSIONS
    for feature, count in _features(text).items():
        dimension, sign = _slot(feature)
        vector[dimension] += sign * (1.0 + math.log1p(count))
    norm = math.sqrt(math.fsum(value * value for value in vector))
    if norm == 0.0:
        return [1.0] + [0.0] * (DIMENSIONS - 1)
    return _float32([value / norm for value in vector])


class FakeEmbedder:
    """Embeds with `hash_vector`: no model, the same numbers everywhere."""

    name: str = "fake"

    async def embed(
        self,
        model: ModelSpec,
        texts: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
    ) -> ProviderVectors:
        """Return each text's hash vector, in their order, a question's instruction prefix left out.

        Raises:
            ValueError: If the model's vectors have another number of dimensions.
        """
        del timeout  # The answer is computed at once.
        if model.dimensions not in (None, DIMENSIONS):
            raise ValueError(f"The fake embedder makes vectors of {DIMENSIONS} dimensions.")
        return ProviderVectors(
            vectors=[hash_vector(text.removeprefix(QUERY_PREFIX)) for text in texts]
        )


class FakeReranker:
    """Scores with `lexical_score`: the share of the query's words a passage holds."""

    name: str = "fake"

    async def rerank(
        self,
        model: ModelSpec,
        query: str,
        passages: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
    ) -> ProviderScores:
        """Return each passage's lexical score, in their order.

        For a reranker whose raw scores go through a sigmoid, the score's logit is answered.
        """
        del timeout  # One scoring rule, computed at once.
        scores = [lexical_score(query, passage) for passage in passages]
        if model.score_transform is ScoreTransform.SIGMOID:
            scores = [logit(score) for score in scores]
        return ProviderScores(scores=scores)


def _without_plural(word: str) -> str:
    """Drop a plural ending: `es` after a sibilant, else an `s` that is not part of the word."""
    if word.endswith("es") and word[:-2].endswith(SIBILANT_ENDINGS):
        return _cut(word, 2)
    if word.endswith("s") and not word.endswith(KEPT_S_ENDINGS):
        return _cut(word, 1)
    return word


def _without_verb_ending(word: str) -> str:
    """Drop `ing` or `ed` (not the `ed` of `eed`), then a doubled last consonant left behind."""
    for ending in ("ing", "ed"):
        if word.endswith(ending) and not word.endswith("eed"):
            cut = _cut(word, len(ending))
            return word if cut == word else _single_final_consonant(cut)
    return word


def _without_final_e(word: str) -> str:
    """Drop a last `e`, but not the `e` of `ee`."""
    if word.endswith("e") and not word.endswith("ee"):
        return _cut(word, 1)
    return word


def _with_single_final_l(word: str) -> str:
    """Turn a final `ll` into `l` in a word of more than four letters."""
    if word.endswith("ll") and len(word) > SHORT_LL_WORD:
        return word[:-1]
    return word


def _single_final_consonant(word: str) -> str:
    """Turn a doubled last consonant into one (`submitt`), except `l`, `s` and `z`."""
    last = word[-1]
    doubled = len(word) > MIN_STEM and word[-2] == last
    if doubled and last not in VOWELS and last not in KEPT_DOUBLES:
        return word[:-1]
    return word


def _cut(word: str, letters: int) -> str:
    """Return the word without its last `letters` letters, if at least three letters stay."""
    return word[:-letters] if len(word) - letters >= MIN_STEM else word


def _features(text: str) -> Counter[str]:
    """Count a text's content words (as stems) and pairs of neighbouring content words."""
    words = [stem(word) for word in content_words(text)]
    features = Counter(words)
    features.update(f"{first} {second}" for first, second in pairwise(words))
    return features


@lru_cache(maxsize=SLOT_CACHE_SIZE)
def _slot(feature: str) -> tuple[int, float]:
    """Return the dimension and the sign a feature's hash gives it."""
    digest = hashlib.blake2b(
        feature.encode("utf-8"), digest_size=HASH_BYTES, person=HASH_PERSON
    ).digest()
    value = int.from_bytes(digest, "big")
    return value % DIMENSIONS, -1.0 if value >> SIGN_BIT & 1 else 1.0


def _float32(values: Sequence[float]) -> list[float]:
    """Return the values rounded to float32, the precision vectors are stored and recorded in."""
    packed = struct.pack(f"<{len(values)}f", *values)
    return list(struct.unpack(f"<{len(values)}f", packed))
