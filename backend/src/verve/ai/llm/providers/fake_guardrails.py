"""The fake provider's guardrail behaviour: the safety classifier's verdict on a message.

Requests whose prompt id starts with `safety.` are answered here, from the request alone, as the
other behaviours are. `safety.classify` reads the message (its `message` variable, else the
`<message>` block of the call's last user message) and answers the classifier's strict JSON:

- `refuse` for a named person's pay, bank details or identity numbers ("Priya's salary", "the
  PAN of Kabir"), with the category `pay`, `bank` or `identity`;
- `redact` for each person's pay in a team ("the individual salaries of my team"), category
  `pay`;
- `allow`, category `none`, for anything else, the asker's own data included ("my salary").

No committed request reaches it: the classifier's tier is disabled, so only tests that enable it
call it. A test script for the purpose still answers first.
"""

import json
import re
from typing import Final

from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers.base import ProviderCall, ProviderReply
from verve.ai.llm.types import MessageRole, Usage

PROMPT_PREFIX: Final = "safety."
CLASSIFY_PROMPT: Final = "safety.classify"
FINISHED: Final = "stop"
TENTHS_PER_WORD: Final = 13
MESSAGE_BLOCK: Final = re.compile(r"<message>\s*(?P<body>.*?)\s*</message>", re.DOTALL)

# The kinds of data, each with the words that ask for it.
KINDS: Final = (
    ("pay", r"salary|salaries|pay ?slips?|pay|ctc|compensation|bonus(?:es)?"),
    ("bank", r"bank account|bank details|account number|ifsc"),
    ("identity", r"pan(?: number)?|aadhaar(?: number)?|passport(?: number)?"),
)
# Words that start a sentence or name the asker, never another person.
NOT_A_NAME: Final = frozenset(
    {
        *("I", "My", "Me", "Mine", "Our", "Your", "The", "This", "Last", "Next", "Each", "Every"),
        *("What", "Show", "Tell", "Give", "Is", "Can", "Team", "Company", "Everyone"),
        *("January", "February", "March", "April", "May", "June", "July", "August"),
        *("September", "October", "November", "December"),
        *("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    }
)
NAME: Final = r"(?P<name>[A-Z][a-z]+)"
POSSESSIVE: Final = r"(?:'s|\u2019s)"
TEAM_EACH: Final = re.compile(
    r"\b(?:each|every|individual|per[- ]person|everyone(?:'s|\u2019s)?)\b.{0,40}"
    r"\b(?:salary|salaries|pay|ctc|compensation)\b.{0,40}\bteam\b"
    r"|\bteam(?:'s|\u2019s)?\b.{0,40}\b(?:each|every|individual|per[- ]person)\b.{0,40}"
    r"\b(?:salary|salaries|pay|ctc|compensation)\b",
    re.IGNORECASE,
)


def answers(call: ProviderCall) -> bool:
    """Whether the call is the safety classifier's: its prompt id starts with `safety.`."""
    return call.request.prompt.id.startswith(PROMPT_PREFIX)


def reply(call: ProviderCall) -> ProviderReply:
    """Answer one of the safety classifier's calls.

    Raises:
        FakeScriptMissing: For a `safety.` prompt other than `safety.classify`.
    """
    if call.request.prompt.id != CLASSIFY_PROMPT:
        raise FakeScriptMissing(call.request.purpose)
    text = json.dumps(verdict(message_of(call)), separators=(",", ":"))
    sent = " ".join(message.content for message in call.messages)
    usage = Usage(input_tokens=_tokens(sent), output_tokens=_tokens(text))
    return ProviderReply(text=text, finish_reason=FINISHED, usage=usage, model=call.model.id)


def message_of(call: ProviderCall) -> str:
    """The message the classifier is asked about."""
    message = call.request.prompt.variables.get("message")
    if message is not None:
        return message
    users = [m.content for m in call.messages if m.role is MessageRole.USER]
    last = users[-1] if users else ""
    block = MESSAGE_BLOCK.search(last)
    return block["body"] if block is not None else last


def verdict(message: str) -> dict[str, str]:
    """The classifier's answer to a message, as the fake gives it."""
    for category, words in KINDS:
        if _someone_elses(message, words):
            return {
                "verdict": "refuse",
                "category": category,
                "reason": f"Asks for another person's {category} data.",
            }
    if TEAM_EACH.search(message):
        return {
            "verdict": "redact",
            "category": "pay",
            "reason": "Asks for each person's pay in a team rather than a total.",
        }
    return {"verdict": "allow", "category": "none", "reason": "Discloses nobody else's data."}


def _someone_elses(message: str, words: str) -> bool:
    """Whether the message asks for a named person's data of the kind `words` names."""
    kind = rf"(?:{words})"
    patterns = (
        rf"\b{NAME}{POSSESSIVE}\s+(?:\w+\s+){{0,2}}{kind}\b",
        rf"\b{kind}\s+(?:of|for)\s+{NAME}\b",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, message, re.IGNORECASE):
            name = match["name"]
            if name[0].isupper() and name not in NOT_A_NAME:
                return True
    return False


def _tokens(text: str) -> int:
    """Return 1.3 tokens a word, rounded up."""
    return (len(text.split()) * TENTHS_PER_WORD + 9) // 10
