"""Turning what a user typed into safe SQL search patterns.

User input never becomes SQL text: these helpers build bind values. `contains_pattern` escapes
`LIKE` wildcards so `50%` finds "50%" and not everything; `prefix_query` keeps only word
characters, so the text-search parser never sees operators.
"""

import re
from typing import Final

LIKE_ESCAPE: Final = "\\"
_WORD: Final = re.compile(r"\w+", re.UNICODE)
MAX_QUERY_WORDS: Final = 8


def contains_pattern(text: str) -> str:
    """Return a `LIKE` pattern matching any value that contains `text`, lower-cased.

    Use it with `LIKE`, escape character `LIKE_ESCAPE` (a backslash), on a lower-cased column.
    """
    escaped = (
        text.lower()
        .replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", LIKE_ESCAPE + "%")
        .replace("_", LIKE_ESCAPE + "_")
    )
    return f"%{escaped}%"


def prefix_query(text: str) -> str | None:
    """Return a `to_tsquery` text matching documents with words that start with each typed word.

    For `"pyth data"` it returns `"pyth:* & data:*"`. Only the first eight words count.

    Returns:
        The query, or `None` when the text has no word characters.
    """
    words = _WORD.findall(text.lower())[:MAX_QUERY_WORDS]
    if not words:
        return None
    return " & ".join(f"{word}:*" for word in words)
