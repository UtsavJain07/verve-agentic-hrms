"""The screen on an MCP tool call's arguments: the message screen, applied to each text field.

Every string field of the arguments (nested ones included: models, lists, tuples and mappings)
longer than 15 characters passes through `screen_input`; the strongest action wins. The verdict
names the fields that tripped the screen, never their values (a mapping's entries are named by
position, since its keys are text too). Enum values are the code's own words, not anyone's
text, so they are never screened.
"""

from collections.abc import Iterator, Mapping
from enum import Enum
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from verve.ai.guardrails.input import InputAction, screen_input

# Shorter texts (ids, dates, enum values) carry no instructions worth screening.
MIN_SCREENED_LENGTH: Final = 16
# The order of strength: a block outranks a flag, which outranks an allow.
STRENGTH: Final = {InputAction.ALLOW: 0, InputAction.FLAG: 1, InputAction.BLOCK: 2}


class ArgumentVerdict(BaseModel):
    """The screen's verdict on a tool call's arguments.

    Attributes:
        action: Whether the call goes on, goes on flagged, or is refused.
        reasons: What the screen found, in a few words each.
        fields: The fields it found something in, by name (`reason` or `items[0].note`).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: InputAction = InputAction.ALLOW
    reasons: list[str] = Field(default_factory=list)
    fields: list[str] = Field(default_factory=list)


def screen_arguments(args: BaseModel) -> ArgumentVerdict:
    """Screen the text fields of a tool call's parsed arguments.

    Args:
        args: The arguments, parsed by the tool's argument model.

    Returns:
        The strongest action of any field, the reasons found (each once, in order) and the
        fields they were found in, by name.
    """
    action = InputAction.ALLOW
    reasons: list[str] = []
    fields: list[str] = []
    for name, value in text_fields(args):
        verdict = screen_input(value)
        if verdict.action is InputAction.ALLOW:
            continue
        if STRENGTH[verdict.action] > STRENGTH[action]:
            action = verdict.action
        fields.append(name)
        reasons.extend(reason for reason in verdict.reasons if reason not in reasons)
    return ArgumentVerdict(action=action, reasons=reasons, fields=fields)


def text_fields(args: BaseModel) -> list[tuple[str, str]]:
    """Return every text of the arguments long enough to screen, with its field's name.

    The guard model scores the same texts the heuristics read, so both read exactly these.

    Args:
        args: The arguments, parsed by the tool's argument model.

    Returns:
        `(name, text)` pairs in the arguments' order, such as `("items[0].note", "...")`.
    """
    return [
        (name, value) for name, value in _strings(args, "") if len(value) >= MIN_SCREENED_LENGTH
    ]


def _strings(value: object, name: str) -> Iterator[tuple[str, str]]:
    """Yield every string inside a value, with the path that reaches it."""
    if isinstance(value, Enum):
        return
    if isinstance(value, str):
        yield name, value
    elif isinstance(value, BaseModel):
        for field_name in type(value).model_fields:
            yield from _strings(getattr(value, field_name), _joined(name, field_name))
    elif isinstance(value, Mapping):
        # A mapping's keys are its caller's text too, so its entries are named by position.
        for index, item in enumerate(value.values()):
            yield from _strings(item, f"{name}[{index}]")
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            yield from _strings(item, f"{name}[{index}]")


def _joined(prefix: str, field_name: str) -> str:
    return f"{prefix}.{field_name}" if prefix else field_name
