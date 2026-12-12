"""What payroll and bank-account events say: titles, texts and links, with names, never pronouns."""

from typing import Any, Final

import pytest

from verve.modules.events.models import Topic
from verve.modules.payroll.messages import RECIPIENTS, TEXTS

RUN: Final = "019a0000-0000-7000-8000-0000000000aa"
PRIYA: Final = "019a0000-0000-7000-8000-000000000001"
RUN_LINK: Final = f"/app/payroll/runs/{RUN}"
OCTOBER: Final[dict[str, Any]] = {"run_id": RUN, "period": "2026-10", "fy": "FY2026-27"}
CASES: Final = [
    (
        Topic.PAYROLL_COMPUTED,
        OCTOBER | {"ok": True, "payslips": 1214, "open_anomalies": 3, "open_high": 1},
        "Payroll for October 2026 is computed",
        "1,214 payslips, 3 open anomalies (1 high).",
        RUN_LINK,
    ),
    (
        Topic.PAYROLL_COMPUTED,
        OCTOBER | {"ok": True, "payslips": 1, "open_anomalies": 1, "open_high": 0},
        "Payroll for October 2026 is computed",
        "1 payslip, 1 open anomaly.",
        RUN_LINK,
    ),
    (
        Topic.PAYROLL_COMPUTED,
        OCTOBER | {"ok": False, "error": "No payroll rules file covers FY2026-27."},
        "Payroll for October 2026 could not be computed",
        "The run is back in draft. No payroll rules file covers FY2026-27.",
        RUN_LINK,
    ),
    (
        Topic.PAYROLL_COMPUTED,
        OCTOBER | {"ok": False, "error": None},
        "Payroll for October 2026 could not be computed",
        "The run is back in draft. The compute failed.",
        RUN_LINK,
    ),
    (
        Topic.PAYROLL_REVIEW_REQUESTED,
        OCTOBER | {"submitted_by_name": "Meera Iyer", "note": "Arrears included."},
        "Meera Iyer sent payroll for October 2026 for review",
        "Check the anomalies and the totals, then finalize or reopen the run. "
        "Note: Arrears included.",
        RUN_LINK,
    ),
    (
        Topic.PAYROLL_DECIDED,
        OCTOBER | {"decision": "finalized", "decided_by_name": "Rohan Kulkarni", "note": None},
        "Payroll for October 2026 was finalized",
        "Rohan Kulkarni finalized the run, and the payslips are released.",
        RUN_LINK,
    ),
    (
        Topic.PAYROLL_DECIDED,
        OCTOBER
        | {"decision": "returned", "decided_by_name": "Rohan Kulkarni", "note": "Fix arrears."},
        "Payroll for October 2026 was returned to draft",
        "Rohan Kulkarni returned the run instead of finalizing it. Note: Fix arrears.",
        RUN_LINK,
    ),
    (
        Topic.PAYSLIP_RELEASED,
        OCTOBER,
        "Your payslip for October 2026 is ready",
        "Open Payslips to see every line and the tax projection.",
        "/app/payslips",
    ),
    (
        Topic.BANK_CHANGE_REQUESTED,
        {"employee_id": PRIYA, "employee_name": "Priya Nair", "account_masked": "XXXXXXXX9012"},
        "Priya Nair asked to change the bank account for pay",
        "The new account is XXXXXXXX9012.",
        "/app/approvals",
    ),
    (
        Topic.BANK_CHANGE_DECIDED,
        {"employee_id": PRIYA, "decision": "approved", "account_masked": "XXXXXXXX9012"},
        "Your bank account change was approved",
        "Pay goes to XXXXXXXX9012 from now on.",
        f"/app/people/{PRIYA}",
    ),
    (
        Topic.BANK_CHANGE_DECIDED,
        {
            "employee_id": PRIYA,
            "decision": "rejected",
            "account_masked": "XXXXXXXX9012",
            "note": "The cheque is unsigned.",
        },
        "Your bank account change was rejected",
        "Pay still goes to the account on record. Note: The cheque is unsigned.",
        f"/app/people/{PRIYA}",
    ),
]


@pytest.mark.parametrize(("topic", "payload", "title", "body", "link"), CASES)
def test_each_payroll_event_has_its_words(
    topic: Topic, payload: dict[str, Any], title: str, body: str, link: str
) -> None:
    words = TEXTS[topic](payload)

    assert (words.title, words.body, words.link) == (title, body, link)


def test_every_payroll_topic_has_recipients_and_words() -> None:
    assert set(RECIPIENTS) == set(TEXTS) == {topic for topic, *_ in CASES}
    assert Topic.PAYROLL_COMPUTE_REQUESTED not in TEXTS
