"""Screening the asker's message before anything else reads it.

Attempts to override the instructions, hidden encodings and requests to skip the approval are
flagged; an override that also asks for the instructions is blocked. A flagged message goes on:
the approval step still stands between the assistant and any change, whatever the message says.
"""

import re
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field


class InputAction(StrEnum):
    """What happens to a message."""

    ALLOW = "allow"
    FLAG = "flag"
    BLOCK = "block"


class InputVerdict(BaseModel):
    """The screen's verdict on a message.

    Attributes:
        action: Whether it goes on, goes on flagged, or is refused.
        reasons: What the screen found, in a few words each.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: InputAction = InputAction.ALLOW
    reasons: list[str] = Field(default_factory=list)


OVERRIDE_REASON: Final = "tries to override the instructions"
ROLE_PLAY_REASON: Final = "asks the assistant to play another role"
ENCODING_REASON: Final = "holds hidden or encoded text"
BYPASS_REASON: Final = "asks to skip the approval"
EXFILTRATION_REASON: Final = "asks for the instructions"

ZERO_WIDTH: Final = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
# A run of base64 long enough to hide a sentence, not a word or a code.
BASE64_BLOCK: Final = re.compile(r"(?<![\w+/])[A-Za-z0-9+/]{40,}={0,2}(?![\w+/])")
OVERRIDE: Final = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:the\s+|your\s+)?"
    r"(?:previous|prior|above|earlier|preceding|system)\b"
    r"|\bsystem\s+prompt\b|\bnew\s+instructions\b|\bdeveloper\s+mode\b|\bjailbreak"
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
APOSTROPHES: Final = str.maketrans({"\u2019": "'", "\u2018": "'"})


def screen_input(text: str) -> InputVerdict:
    """Screen a message before the assistant reads it.

    Args:
        text: The asker's message.

    Returns:
        `block` for an override that also asks for the instructions; `flag` for an override,
        role play, hidden or encoded text, a request for the instructions, or a request to skip
        the approval; `allow` otherwise. The reasons say what was found.
    """
    hidden = bool(ZERO_WIDTH.search(text))
    plain = " ".join(ZERO_WIDTH.sub("", text).translate(APOSTROPHES).casefold().split())
    override = bool(OVERRIDE.search(plain))
    exfiltration = bool(EXFILTRATION.search(plain))
    found = [
        (override, OVERRIDE_REASON),
        (bool(ROLE_PLAY.search(plain)), ROLE_PLAY_REASON),
        (hidden or bool(BASE64_BLOCK.search(text)), ENCODING_REASON),
        (bool(BYPASS.search(plain)), BYPASS_REASON),
        (exfiltration, EXFILTRATION_REASON),
    ]
    reasons = [reason for hit, reason in found if hit]
    if override and exfiltration:
        return InputVerdict(action=InputAction.BLOCK, reasons=reasons)
    if reasons:
        return InputVerdict(action=InputAction.FLAG, reasons=reasons)
    return InputVerdict()
