"""The web app's audit filter offers exactly the actions and kinds of thing the API records.

The filter's lists live in the web app's code. These tests read the API's code for the
actions it records, so an action added on one side and not the other fails here.
"""

import re
from pathlib import Path
from typing import Final

from verve.modules.knowledge.documents import DOCUMENT_AGGREGATE
from verve.modules.knowledge.versions import VERSION_AGGREGATE
from verve.modules.org.service import JOB_CHANGE_ACTIONS
from verve.modules.payroll.finalize import RUN_AGGREGATE
from verve.modules.recruiting.fairness import ENTITY_TYPE as FAIRNESS_AUDIT

ROOT: Final = Path(__file__).resolve().parents[3]
SOURCE: Final = ROOT / "backend" / "src" / "verve"
WEB_VOCABULARY: Final = ROOT / "frontend" / "src" / "lib" / "audit" / "format.ts"

# `action="leave_type.created"` as an argument, or `action = "..."` just before one.
LITERAL_ACTION: Final = re.compile(r'\baction\s*=\s*"([a-z_]+\.[a-z_]+)"')
# `action=f"leave_request.{request.status}"`: an action named after a request's new status.
STATUS_ACTION: Final = re.compile(r'\baction\s*=\s*f"([a-z_]+)\.\{')
LITERAL_ENTITY: Final = re.compile(r'\bentity_type\s*=\s*"([a-z_]+)"')
# The requests whose decision is recorded as their new status, and the statuses it gives.
DECIDED: Final = {"bank_change", "leave_request", "regularisation"}
DECISIONS: Final = ("approved", "rejected")


def sources() -> list[str]:
    """The text of every module of the API."""
    return [path.read_text(encoding="utf-8") for path in sorted(SOURCE.rglob("*.py"))]


def between(text: str, start: str, end: str) -> str:
    """The text from `start` up to the first `end` after it."""
    begin = text.index(start)
    return text[begin : text.index(end, begin)]


def web_actions() -> set[str]:
    """The actions the web app's filter offers."""
    groups = between(WEB_VOCABULARY.read_text(encoding="utf-8"), "AUDIT_ACTION_GROUPS", "\n];")
    return set(re.findall(r'"([a-z_]+\.[a-z_]+)"', groups))


def web_entity_types() -> set[str]:
    """The kinds of thing the web app's filter offers."""
    labels = between(WEB_VOCABULARY.read_text(encoding="utf-8"), "const ENTITY_LABELS", "\n}")
    return set(re.findall(r'^\s+([a-z_]+): "', labels, re.MULTILINE))


def test_only_decided_requests_name_their_action_after_a_status() -> None:
    subjects = {subject for text in sources() for subject in STATUS_ACTION.findall(text)}
    assert subjects == DECIDED


def test_the_filter_offers_every_action_the_api_records() -> None:
    recorded = set(JOB_CHANGE_ACTIONS.values())
    recorded |= {f"{subject}.{decision}" for subject in DECIDED for decision in DECISIONS}
    for text in sources():
        recorded.update(LITERAL_ACTION.findall(text))
    assert web_actions() == recorded


def test_the_filter_offers_every_kind_of_thing_the_api_records_events_about() -> None:
    # The kinds the API names by a constant rather than a literal.
    recorded = {RUN_AGGREGATE, DOCUMENT_AGGREGATE, VERSION_AGGREGATE, FAIRNESS_AUDIT}
    for text in sources():
        recorded.update(LITERAL_ENTITY.findall(text))
    assert web_entity_types() == recorded
