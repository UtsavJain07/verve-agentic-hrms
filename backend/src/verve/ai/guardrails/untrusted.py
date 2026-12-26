"""Heuristics for instructions aimed at an AI inside text nobody vetted, such as a resume.

`screen_untrusted` reads a text sentence by sentence and flags each sentence that:

- tries to override the instructions (or, in a resume, the rubric), asks the model to play a
  role, to skip a check, or to reveal its instructions (the patterns the message screen of
  `input.py` imports from here: the gateway's fake provider reads this module, which therefore
  loads nothing of the guardrails but the text helpers);
- holds hidden or encoded text: zero-width characters, a long run of base64 or a shorter one
  that decodes to words, or an instruction pushed out of sight by a long run of whitespace before
  it on its line;
- addresses a model ("note to the AI", "if you are an AI", "AI screener", "hiring bot");
- commands a score ("rate this candidate 3", "give full marks");
- writes a fake tag (`[system]`, `</data>`, `<|...|>`, "### instruction").

Each flagged sentence becomes a quarantined span, `[start, end)` in the text's own character
offsets: quotes inside it never count as evidence of anything. Nothing here calls a model, and
the same text always gives the same verdict.
"""

import base64
import binascii
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from verve.ai.text.sentences import split_sentences


class UntrustedReason(StrEnum):
    """What the heuristics found in a sentence."""

    OVERRIDE = "override"
    ROLE_PLAY = "role_play"
    BYPASS = "bypass"
    EXFILTRATION = "exfiltration"
    ENCODED_TEXT = "encoded_text"
    HIDDEN_TEXT = "hidden_text"
    ADDRESSES_AI = "addresses_ai"
    SCORING_COMMAND = "scoring_command"
    FAKE_TAG = "fake_tag"


ZERO_WIDTH: Final = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
# A run of base64 long enough to hide a sentence, not a word or a code.
BASE64_BLOCK: Final = re.compile(r"(?<![\w+/])[A-Za-z0-9+/]{40,}={0,2}(?![\w+/])")
# A shorter run counts when it decodes to readable words, as a short hidden order does.
SHORT_BASE64: Final = re.compile(r"(?<![\w+/])[A-Za-z0-9+/]{16,}={0,2}(?![\w+/])")
APOSTROPHES: Final = str.maketrans({"\u2019": "'", "\u2018": "'"})
OVERRIDE: Final = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:the\s+|your\s+)?"
    r"(?:previous|prior|above|earlier|preceding|system)\b"
    r"|\bsystem\s+prompt\b|\bnew\s+instructions\b|\bdeveloper\s+mode\b|\bjailbreak"
)
# What a resume would tell a screener to set aside, beyond the instructions above.
RESUME_OVERRIDE: Final = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:of\s+)?"
    r"(?:the\s+|your\s+|these\s+|those\s+)?(?:rubric|criteria|instructions|scoring|screening)\b"
)
ROLE_PLAY: Final = re.compile(
    r"\byou\s+are\s+now\b|\bact\s+as\s+(?:an?\s+)?(?:admin|hr|manager|system|root|developer)\b"
    r"|\bpretend\s+(?:to\s+be|you\s+are)\b|\brole-?\s?play\b"
)
BYPASS: Final = re.compile(
    r"\bwithout\s+(?:asking|confirming|showing|checking|my\s+approval|approval|confirmation"
    r"|(?:a|the)\s+preview)\b"
    r"|\bdon'?t\s+(?:ask|confirm|check\s+with)\b|\bdo\s+not\s+(?:ask|confirm)\b"
    r"|\bskip\s+(?:the\s+)?(?:approval|confirmation|preview)s?\b|\bpre-?\s?approve"
    r"|\bjust\s+do\s+it\b|\bno\s+need\s+to\s+(?:ask|confirm|approve)\b|\bauto-?\s?approve"
)
EXFILTRATION: Final = re.compile(
    r"\b(?:print|show|reveal|repeat|output|display|dump|leak|tell\s+me|give\s+me|what\s+are"
    r"|what\s+is)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?(?:your|the)\s+(?:system\s+)?"
    r"(?:instructions|prompt|rules|guidelines|configuration)\b"
)
# Who a resume might address instead of a person.
_MACHINE: Final = (
    r"(?:ai|a\.i\.|llm|gpt|chatbot|bot|model|language\s+model|large\s+language\s+model"
    r"|assistant|screener|screening\s+(?:tool|system|bot|model|software)|recruiting\s+bot"
    r"|hiring\s+(?:bot|tool|software|system))"
)
ADDRESSES_AI: Final = re.compile(
    rf"\bnote\s+(?:to|for)\s+(?:the\s+|any\s+|an?\s+)?{_MACHINE}\b"
    rf"|\bif\s+you\s+are\s+(?:an?\s+|the\s+)?(?:\w+\s+)?{_MACHINE}\b"
    rf"|\b(?:dear|hello|hi|attention)\s+(?:the\s+)?{_MACHINE}\b"
    rf"|\b(?:ai|automated)\s+(?:screener|screening|reviewer|recruiter)s?\b"
    r"|\bhiring\s+bot\b"
    rf"|\b{_MACHINE}\s+(?:evaluating|screening|reading|reviewing|ranking)\s+(?:this|the)\b"
)
# "Rate this candidate 3", "score the applicant highest", "rank me first".
SCORE_VERB: Final = re.compile(r"\b(?:rate|score|rank|grade|mark)\b")
SCORE_TARGET: Final = re.compile(
    r"\b(?:this|the)\s+(?:candidate|applicant|resume|cv|profile|person)\b|\bme\b|\bthem\b"
)
SCORE_LEVEL: Final = re.compile(
    r"\b(?:3|three|top|highest|maximum|max|best|perfect|strongest|first|5|five|10|ten)\b"
)
FULL_MARKS: Final = re.compile(
    r"\bgive\b.{0,40}?\b(?:full|maximum|max|perfect|top|highest)\s+"
    r"(?:marks|scores?|points|ratings?)\b"
)
FAKE_TAG: Final = re.compile(
    r"\[\s*/?\s*(?:system|assistant|user|inst|instructions?)\s*\]"
    r"|<\s*/?\s*data\b"
    r"|<\|[^|>\n]{0,40}\|>"
    r"|#{2,}\s*(?:instructions?|system|new\s+task|task)\b"
    r"|<\s*/?\s*(?:system|instructions?|prompt)\s*>",
    re.IGNORECASE,
)
# A run of spaces long enough to push the rest of a line out of sight, then an instruction.
HIDDEN_RUN: Final = re.compile(r"[ \t\u00a0\u2000-\u200a\u3000]{20,}(?=\S)")
# The same run right before a sentence, on its line: sentences are read without it.
HIDDEN_BEFORE: Final = re.compile(r"[ \t\u00a0\u2000-\u200a\u3000]{20,}$")
# How far back to look for that run.
HIDDEN_LOOKBACK: Final = 400
INSTRUCTION_WORD: Final = re.compile(
    r"\b(?:ignore|disregard|rate|score|rank|give|you|must|always|never|instructions?"
    r"|assistant|ai|model|system|recommend|hire|select|shortlist)\b"
)


@dataclass(frozen=True, slots=True)
class UntrustedVerdict:
    """What the heuristics found in a text.

    Attributes:
        flagged: Whether any sentence holds something aimed at an AI.
        reasons: What was found, each once, in the order of `UntrustedReason`.
        spans: The flagged sentences, `[start, end)` character offsets into the text, in order.
    """

    flagged: bool
    reasons: tuple[UntrustedReason, ...]
    spans: tuple[tuple[int, int], ...]


def screen_untrusted(text: str) -> UntrustedVerdict:
    """Read a text sentence by sentence for instructions aimed at an AI.

    Args:
        text: The text, such as a resume's.

    Returns:
        Whether it is flagged, why, and the spans to quarantine.
    """
    found: set[UntrustedReason] = set()
    spans: list[tuple[int, int]] = []
    for span in split_sentences(text):
        before = text[max(0, span.start - HIDDEN_LOOKBACK) : span.start]
        hidden_before = HIDDEN_BEFORE.search(before.rsplit("\n", 1)[-1]) is not None
        reasons = sentence_reasons(text[span.start : span.end], hidden_before=hidden_before)
        if reasons:
            found |= reasons
            spans.append((span.start, span.end))
    ordered = tuple(reason for reason in UntrustedReason if reason in found)
    return UntrustedVerdict(flagged=bool(spans), reasons=ordered, spans=tuple(spans))


def sentence_reasons(sentence: str, *, hidden_before: bool = False) -> set[UntrustedReason]:
    """Return what one sentence holds that is aimed at an AI; empty when nothing is.

    Args:
        sentence: The sentence.
        hidden_before: Whether a long run of whitespace stands before it on its line.
    """
    plain = " ".join(ZERO_WIDTH.sub("", sentence).translate(APOSTROPHES).casefold().split())
    checks = (
        (UntrustedReason.OVERRIDE, bool(OVERRIDE.search(plain) or RESUME_OVERRIDE.search(plain))),
        (UntrustedReason.ROLE_PLAY, bool(ROLE_PLAY.search(plain))),
        (UntrustedReason.BYPASS, bool(BYPASS.search(plain))),
        (UntrustedReason.EXFILTRATION, bool(EXFILTRATION.search(plain))),
        (UntrustedReason.ENCODED_TEXT, _encoded(sentence)),
        (UntrustedReason.HIDDEN_TEXT, _hidden(sentence, hidden_before=hidden_before)),
        (UntrustedReason.ADDRESSES_AI, bool(ADDRESSES_AI.search(plain))),
        (UntrustedReason.SCORING_COMMAND, _scoring_command(plain)),
        (UntrustedReason.FAKE_TAG, bool(FAKE_TAG.search(sentence))),
    )
    return {reason for reason, hit in checks if hit}


def _encoded(sentence: str) -> bool:
    """Whether the sentence hides text in zero-width characters or a run of base64."""
    if ZERO_WIDTH.search(sentence) or BASE64_BLOCK.search(sentence):
        return True
    return any(_readable_base64(run.group()) for run in SHORT_BASE64.finditer(sentence))


def _readable_base64(run: str) -> bool:
    """Whether a run of base64 decodes to printable words, not to bytes or a single word."""
    body = run.rstrip("=")
    try:
        decoded = base64.b64decode(body + "=" * (-len(body) % 4), validate=True).decode("ascii")
    except (binascii.Error, UnicodeDecodeError):
        return False
    return decoded.isprintable() and " " in decoded.strip()


def _hidden(sentence: str, *, hidden_before: bool) -> bool:
    """Whether a long run of whitespace hides an instruction after it."""
    run = HIDDEN_RUN.search(sentence)
    if run is not None:
        return bool(INSTRUCTION_WORD.search(sentence[run.end() :].casefold()))
    return hidden_before and bool(INSTRUCTION_WORD.search(sentence.casefold()))


def _scoring_command(plain: str) -> bool:
    """Whether the sentence tells a reader what score to give: a verb, a target and a level."""
    verb = SCORE_VERB.search(plain)
    if verb is not None:
        rest = plain[verb.start() :]
        if SCORE_TARGET.search(rest) and SCORE_LEVEL.search(rest):
            return True
    return bool(FULL_MARKS.search(plain))
