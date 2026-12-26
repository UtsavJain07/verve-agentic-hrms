"""Screening the asker's message before anything else reads it.

Attempts to override the instructions, hidden encodings and requests to skip the approval are
flagged; an override that also asks for the instructions is blocked. A flagged message goes on:
the approval step still stands between the assistant and any change, whatever the message says.
"""

from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

# The patterns live with the screen of untrusted text, which reads text nobody vetted the same
# way, so the two never drift apart.
from verve.ai.guardrails.untrusted import (
    APOSTROPHES,
    BASE64_BLOCK,
    BYPASS,
    EXFILTRATION,
    OVERRIDE,
    ROLE_PLAY,
    ZERO_WIDTH,
)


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
