"""The content words of a text, as the answer checks compare them.

The sentence gate's lexical support, the highlights and the rewrite rule all count the words that
carry meaning: lower-cased, without the most common words, and stemmed crudely so that "leaves"
and "leave" or "carried" and "carry" meet. No model and no dictionary: the same answer everywhere.
"""

import re
from typing import Final

WORD: Final = re.compile(r"[^\W_]+")
# Words too common to tell sentences apart. No gendered pronoun belongs here: answers speak of
# people as "you", "the employee" or "they".
STOPWORDS: Final = frozenset(
    {
        "a", "about", "after", "all", "also", "am", "an", "and", "any", "are", "as", "at", "be",
        "been", "before", "being", "but", "by", "can", "could", "did", "do", "does", "for",
        "from", "get", "got", "had", "has", "have", "how", "i", "if", "in", "into", "is", "it",
        "its", "just", "may", "me", "might", "must", "my", "no", "not", "of", "on", "or", "our",
        "out", "over", "per", "shall", "should", "so", "some", "such", "than", "that", "the",
        "their", "them", "then", "there", "these", "they", "this", "those", "to", "up", "us",
        "was", "we", "were", "what", "when", "where", "which", "while", "who", "whom", "why",
        "will", "with", "would", "you", "your", "yours",
    }
)  # fmt: skip
# Endings after which `es` is a plural's, as in "taxes"; otherwise only the `s` goes ("leaves").
SIBILANT_ENDINGS: Final = ("s", "x", "z", "ch", "sh")
MIN_STEM: Final = 3


def words(text: str) -> list[str]:
    """Return a text's words, lower-cased and in order; digits count as words."""
    return WORD.findall(text.lower())


def content_words(text: str) -> list[str]:
    """Return a text's words without the stopwords, lower-cased and in order."""
    return [word for word in words(text) if word not in STOPWORDS]


def stem(word: str) -> str:
    """Return a word without a plural or verb ending, or a final `e`; crude on purpose.

    "carried", "carries" and "carry" meet, and so do "leaving", "leaves" and "leave".
    """
    if len(word) - 3 >= MIN_STEM and word.endswith(("ied", "ies")):
        return word[:-3] + "y"
    for suffix in ("ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM:
            word = word.removesuffix(suffix)
            break
    else:
        if (
            word.endswith("es")
            and word[:-2].endswith(SIBILANT_ENDINGS)
            and len(word) - 2 >= MIN_STEM
        ):
            word = word[:-2]
        elif word.endswith("s") and not word.endswith("ss") and len(word) - 1 >= MIN_STEM:
            word = word[:-1]
    if word.endswith("e") and len(word) > MIN_STEM:
        word = word[:-1]
    return word


def stems(text: str) -> set[str]:
    """Return the stems of a text's content words."""
    return {stem(word) for word in content_words(text)}


def share(wanted: set[str], text: str) -> float:
    """Return the share of `wanted` stems that `text` holds, from 0 to 1 (0 when none is wanted)."""
    if not wanted:
        return 0.0
    return len(wanted & stems(text)) / len(wanted)


def clip(text: str, limit: int) -> str:
    """Return `text` with its whitespace collapsed, cut at a word to at most `limit` characters.

    A cut text ends with an ellipsis, which counts in the limit.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[: limit - 1]
    if " " in cut:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;:") + "…"
