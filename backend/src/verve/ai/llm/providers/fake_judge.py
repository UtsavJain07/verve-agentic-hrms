"""The fake provider's judge behaviour: grading an evaluation answer against its rubric.

Requests whose prompt id starts with `eval.` (the evaluations' judge) are sent here, from the
request alone, as the other behaviours are: nothing reads a clock, draws a random number or makes
an id, so recording from the fake and replaying give the same calls.

- `eval.judge` grades from the prompt's variables by two model-free rules. Correctness counts the
  key facts listed under "What a good answer holds" that the answer holds, matched as the
  evaluations match key facts (lower case, one space, no currency sign, digits ungrouped): all of
  them is `correct`, some `partial`, none `incorrect`; with no key facts listed, an answer with
  every sentence supported is `correct`, else `partial`. A numbered sentence whose content words
  share no stem with the sources' text is unsupported, and the answer is grounded when none is.
  That is enough to check the pipeline and never a number anyone quotes.
- Any other `eval.` prompt has no behaviour and raises `FakeScriptMissing`.

A test script for the purpose still answers first, as it does for every behaviour.
"""

import json
import re
from collections.abc import Callable, Mapping
from typing import Final

from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers.base import ProviderCall, ProviderReply
from verve.ai.llm.providers.fake_vectors import stems
from verve.ai.llm.types import Usage

PROMPT_PREFIX: Final = "eval."
JUDGE_PROMPT: Final = "eval.judge"
FINISHED: Final = "stop"
# 1.3 tokens a word, rounded up, in whole numbers: tenths of a token per word.
TENTHS_PER_WORD: Final = 13

# The prompt's layout: data inside `<data kind="...">` wrappers, the answer's sentences one a line
# as `[n] text`, the key facts one a line as `- fact`.
DATA_BLOCK: Final = re.compile(r'<data kind="[a-z_]+">(?P<body>.*?)</data>', re.DOTALL)
ANSWER_LINE: Final = re.compile(r"^\[(?P<number>[0-9]+)\] ?(?P<text>.*)$", re.MULTILINE)
FACT_LINE: Final = re.compile(r"^- (?P<fact>.+)$", re.MULTILINE)
# The evaluations' key-fact normalisation: a currency sign before a number, and digit grouping.
CURRENCY: Final = re.compile(r"(?:₹|\brs\.?)\s*(?=\d)")
DIGIT_GROUPING: Final = re.compile(r"(?<=\d),(?=\d)")


def answers(call: ProviderCall) -> bool:
    """Whether the call is the judge's: its prompt id starts with `eval.`."""
    return call.request.prompt.id.startswith(PROMPT_PREFIX)


def reply(call: ProviderCall) -> ProviderReply:
    """Answer one of the judge's calls from its prompt variables.

    Raises:
        FakeScriptMissing: For an `eval.` prompt the fake has no behaviour for.
    """
    behaviour = BEHAVIOURS.get(call.request.prompt.id)
    if behaviour is None:
        raise FakeScriptMissing(call.request.purpose)
    text = behaviour(call.request.prompt.variables)
    return ProviderReply(
        text=text, finish_reason=FINISHED, usage=_usage(call, text), model=call.model.id
    )


def judge(variables: Mapping[str, str]) -> str:
    """Return the verdict's JSON for one item (see the module)."""
    sentences = numbered(variables.get("answer", ""))
    facts = key_facts(variables.get("expected", ""))
    evidence: set[str] = set()
    for body in data_bodies(variables.get("evidence", "")):
        evidence |= stems(body)
    unsupported = [
        number for number, text in sentences if (words := stems(text)) and not words & evidence
    ]
    answer = " ".join(text for _, text in sentences)
    found = sum(fact_found(fact, answer) for fact in facts)
    if facts:
        correctness = "correct" if found == len(facts) else "partial" if found else "incorrect"
    else:
        correctness = "partial" if unsupported else "correct"
    reason = (
        f"{found} of {len(facts)} key facts found; "
        f"{len(unsupported)} of {len(sentences)} sentences without support in the sources."
    )
    verdict = {
        "correctness": correctness,
        "grounded": not unsupported,
        "unsupported": unsupported,
        "reason": reason,
    }
    return json.dumps(verdict, ensure_ascii=False)


def data_bodies(text: str) -> list[str]:
    """Return the text inside each `<data kind="...">` wrapper, in order."""
    return [match["body"] for match in DATA_BLOCK.finditer(text)]


def numbered(text: str) -> list[tuple[int, str]]:
    """Return the answer's numbered sentences, from inside its data wrapper when it has one."""
    bodies = data_bodies(text)
    lines = "\n".join(bodies) if bodies else text
    return [(int(match["number"]), match["text"].strip()) for match in ANSWER_LINE.finditer(lines)]


def key_facts(text: str) -> list[str]:
    """Return the key facts listed one a line as `- fact`."""
    return [match["fact"].strip() for match in FACT_LINE.finditer(text)]


def normalise_fact(text: str) -> str:
    """Return text for a key-fact match: lower case, one space, no currency, digits ungrouped."""
    lowered = " ".join(text.casefold().split())
    return DIGIT_GROUPING.sub("", CURRENCY.sub("", lowered))


def fact_found(fact: str, text: str) -> bool:
    """Whether a key fact is in a text, both normalised."""
    return normalise_fact(fact) in normalise_fact(text)


BEHAVIOURS: Final[Mapping[str, Callable[[Mapping[str, str]], str]]] = {JUDGE_PROMPT: judge}


def _usage(call: ProviderCall, answer: str) -> Usage:
    """Count 1.3 tokens a word of the messages sent and of the answer, rounded up."""
    sent = " ".join(message.content for message in call.messages)
    return Usage(input_tokens=_tokens(sent), output_tokens=_tokens(answer))


def _tokens(text: str) -> int:
    """Return 1.3 tokens a word, rounded up."""
    return (len(text.split()) * TENTHS_PER_WORD + 9) // 10
