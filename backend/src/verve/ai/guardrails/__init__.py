"""Guardrails: the checks on every sentence of an answer, and the screen on every message.

Each sentence passes its checks before anyone sees it, and each message passes the screen before
the assistant reads it.
"""

from verve.ai.guardrails.citations import check_citations
from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.guardrails.input import InputAction, InputVerdict, screen_input
from verve.ai.guardrails.numbers import NumberKind, NumberMention, normalise_number, numbers_in
from verve.ai.guardrails.provenance import NumberPool, check_numbers
from verve.ai.guardrails.scope import DirectoryEntry, DirectoryIndex, VisibleSet, check_scope
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck, Verdict, passing

__all__ = [
    "DataKind",
    "DirectoryEntry",
    "DirectoryIndex",
    "GuardAction",
    "GuardCheck",
    "InputAction",
    "InputVerdict",
    "NumberKind",
    "NumberMention",
    "NumberPool",
    "Verdict",
    "VisibleSet",
    "check_citations",
    "check_numbers",
    "check_scope",
    "mark_untrusted",
    "normalise_number",
    "numbers_in",
    "passing",
    "screen_input",
]
