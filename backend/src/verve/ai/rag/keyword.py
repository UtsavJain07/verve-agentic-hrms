"""The keyword stage's query: the question's words joined with OR, as a bind value.

`websearch_to_tsquery` joins words with AND, so a question in plain language ("Can I carry
forward unused sick leave?") finds only passages that hold every one of its words, which is
almost none. Joining them with OR lets `ts_rank_cd` rank passages by how many they hold, and
Postgres's English configuration drops the stopwords itself.

The query is built from word characters only, so the text-search parser never sees an operator a
user typed, and it is passed as a bind value, never as SQL text.
"""

import re
from typing import Final

WORD: Final = re.compile(r"[^\W_]+")
MAX_TERMS: Final = 16


def keyword_query(question: str) -> str | None:
    """Return the `to_tsquery` text that finds passages holding any of the question's words.

    Each distinct word counts once. A question of more than 16 distinct words keeps its 16
    longest (the earlier of equally long ones), which keeps the words that say most and drops the
    short ones that are mostly stopwords; the words keep the question's order.

    Returns:
        Such as `"carry | forward | unused | sick | leave"`, or `None` when the question has no
        word characters.
    """
    distinct = list(dict.fromkeys(WORD.findall(question.lower())))
    if len(distinct) > MAX_TERMS:
        by_length = sorted(range(len(distinct)), key=lambda at: (-len(distinct[at]), at))
        kept = sorted(by_length[:MAX_TERMS])
        distinct = [distinct[at] for at in kept]
    return " | ".join(distinct) or None
