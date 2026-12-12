"""Who hears of each payroll event, and what they read.

`RECIPIENTS` and `TEXTS` map each payroll topic to its rules; the notifications registry merges
them with the other modules'. `payroll.compute_requested` is internal and has none.

- `payroll.computed`: the HR user who asked for the compute.
- `payroll.review_requested`: the HR users who may finalize the run (not its preparer or its
  submitter).
- `payroll.decided`: the run's preparer and its submitter.
- `payslip.released`: everyone the run pays.
- `bank_change.requested`: every HR user except the person who asked.
- `bank_change.decided`: the person who asked.

Messages name people; they never refer to anyone by pronoun.
"""

import uuid
from collections.abc import Iterable, Mapping
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.events.models import Topic
from verve.modules.identity.models import User
from verve.modules.notifications.rules import (
    Recipient,
    RecipientRule,
    TextRule,
    Wording,
    hr_users,
    users_of,
)
from verve.modules.payroll.finalize import eligible_finalizers
from verve.modules.payroll.models import Payslip
from verve.modules.payroll.periods import month_label

APPROVALS_LINK: Final = "/app/approvals"
PAYSLIPS_LINK: Final = "/app/payslips"


def run_link(payload: Mapping[str, Any]) -> str:
    """Return the page of the run an event is about."""
    return f"/app/payroll/runs/{payload['run_id']}"


async def users_by_id(session: AsyncSession, user_ids: Iterable[Any]) -> list[Recipient]:
    """Return the given users that are still active, in a stable order."""
    wanted = sorted({uuid.UUID(str(value)) for value in user_ids if value})
    if not wanted:
        return []
    rows = await session.execute(
        select(User.id, User.email).where(User.id.in_(wanted), User.is_active).order_by(User.id)
    )
    return [Recipient(user_id, email) for user_id, email in rows]


# Recipients


async def _compute_asker(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_by_id(session, [payload.get("computed_by")])


async def _finalizers(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await eligible_finalizers(session, uuid.UUID(str(payload["run_id"])))


async def _preparers(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_by_id(session, [payload.get("computed_by"), payload.get("submitted_by")])


async def _people_paid(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    run_id = uuid.UUID(str(payload["run_id"]))
    people = await session.scalars(select(Payslip.employee_id).where(Payslip.run_id == run_id))
    return await users_of(session, [str(person) for person in people])


async def _hr_but_the_asker(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await hr_users(session, payload.get("employee_id"))


async def _asker(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_of(session, [payload.get("employee_id")])


# Words


def _count(number: Any, one: str, many: str) -> str:
    value = int(number)
    return f"{value:,} {one if value == 1 else many}"


def _note(payload: Mapping[str, Any]) -> str:
    return f" Note: {payload['note']}" if payload.get("note") else ""


def _computed(payload: Mapping[str, Any]) -> Wording:
    month = month_label(str(payload["period"]))
    if not payload.get("ok", True):
        return Wording(
            title=f"Payroll for {month} could not be computed",
            body=f"The run is back in draft. {payload.get('error') or 'The compute failed.'}",
            link=run_link(payload),
        )
    open_anomalies = _count(payload.get("open_anomalies", 0), "open anomaly", "open anomalies")
    high = int(payload.get("open_high", 0))
    return Wording(
        title=f"Payroll for {month} is computed",
        body=f"{_count(payload.get('payslips', 0), 'payslip', 'payslips')}, {open_anomalies}"
        + (f" ({high:,} high)." if high else "."),
        link=run_link(payload),
    )


def _review_requested(payload: Mapping[str, Any]) -> Wording:
    month = month_label(str(payload["period"]))
    return Wording(
        title=f"{payload['submitted_by_name']} sent payroll for {month} for review",
        body="Check the anomalies and the totals, then finalize or reopen the run."
        + _note(payload),
        link=run_link(payload),
    )


def _decided(payload: Mapping[str, Any]) -> Wording:
    month = month_label(str(payload["period"]))
    decider = payload.get("decided_by_name") or "HR"
    if payload.get("decision") == "finalized":
        return Wording(
            title=f"Payroll for {month} was finalized",
            body=f"{decider} finalized the run, and the payslips are released.",
            link=run_link(payload),
        )
    return Wording(
        title=f"Payroll for {month} was returned to draft",
        body=f"{decider} returned the run instead of finalizing it.{_note(payload)}",
        link=run_link(payload),
    )


def _released(payload: Mapping[str, Any]) -> Wording:
    month = month_label(str(payload["period"]))
    return Wording(
        title=f"Your payslip for {month} is ready",
        body="Open Payslips to see every line and the tax projection.",
        link=PAYSLIPS_LINK,
    )


def _bank_change_requested(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} asked to change the bank account for pay",
        body=f"The new account is {payload['account_masked']}.",
        link=APPROVALS_LINK,
    )


def _bank_change_decided(payload: Mapping[str, Any]) -> Wording:
    link = f"/app/people/{payload['employee_id']}"
    if payload.get("decision") == "approved":
        return Wording(
            title="Your bank account change was approved",
            body=f"Pay goes to {payload['account_masked']} from now on.{_note(payload)}",
            link=link,
        )
    return Wording(
        title="Your bank account change was rejected",
        body=f"Pay still goes to the account on record.{_note(payload)}",
        link=link,
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {
    Topic.PAYROLL_COMPUTED: _compute_asker,
    Topic.PAYROLL_REVIEW_REQUESTED: _finalizers,
    Topic.PAYROLL_DECIDED: _preparers,
    Topic.PAYSLIP_RELEASED: _people_paid,
    Topic.BANK_CHANGE_REQUESTED: _hr_but_the_asker,
    Topic.BANK_CHANGE_DECIDED: _asker,
}
TEXTS: Final[Mapping[Topic, TextRule]] = {
    Topic.PAYROLL_COMPUTED: _computed,
    Topic.PAYROLL_REVIEW_REQUESTED: _review_requested,
    Topic.PAYROLL_DECIDED: _decided,
    Topic.PAYSLIP_RELEASED: _released,
    Topic.BANK_CHANGE_REQUESTED: _bank_change_requested,
    Topic.BANK_CHANGE_DECIDED: _bank_change_decided,
}
