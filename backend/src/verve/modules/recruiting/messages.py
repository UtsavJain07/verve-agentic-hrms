"""Who hears of each recruiting event, what they read, and the emails candidates get.

`RECIPIENTS` and `TEXTS` map each recruiting topic to its rules, and `EXTERNAL_EMAILS` to the
email its candidate gets, if any; the notifications registry merges them with the other
modules'. A topic without rules has no messages, and the notify consumer refuses its events.

- `requisition.requested`: every HR user but the person who asked.
- `requisition.decided`: the person who asked, and the hiring manager.
- `application.received`: the hiring manager, and HR too when it came from the careers form; the
  candidate gets an acknowledgement.
- `interview.scheduled` and `interview.cancelled`: the panel, but not whoever made the change;
  the candidate gets the invite or the cancellation, with its calendar entry.
- `scorecard.submitted`: the hiring manager, unless they wrote it.
- `offer.sent`: the hiring manager; the candidate gets the letter.
- `offer.decided`: the hiring manager, and every HR user but the one who recorded it.

Messages name people, never refer to anyone by pronoun, and never carry pay, a grade band or a
rejection reason. Candidates' emails go to the demo outbox only.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ
from verve.modules.events.models import DomainEvent, Topic
from verve.modules.notifications.rules import (
    ExternalEmail,
    ExternalEmailRule,
    Recipient,
    RecipientRule,
    TextRule,
    Wording,
    date_text,
    hr_users,
    users_of,
)
from verve.modules.recruiting.invites import Invite, calendar_text

APPROVALS_LINK: Final = "/app/approvals"
KIND_WORDS: Final = {
    "screening_call": "screening call",
    "technical": "technical interview",
    "case_study": "case study",
    "hiring_manager": "hiring manager interview",
    "final": "final interview",
}
MODE_WORDS: Final = {"video": "on a video call", "onsite": "at the office"}


def job_link(payload: Mapping[str, Any]) -> str:
    """Return the job's pipeline, with the application open when the event names one."""
    link = f"/app/recruiting/jobs/{payload['requisition_id']}"
    if payload.get("application_id"):
        link += f"?application={payload['application_id']}"
    return link


def interview_link(payload: Mapping[str, Any]) -> str:
    """Return the interview's page."""
    return f"/app/recruiting/interviews/{payload['interview_id']}"


def when_text(value: Any) -> str:
    """Return an instant as company time, such as `Mon 2 Nov 2026, 10:00 IST`."""
    instant = datetime.fromisoformat(str(value)).astimezone(COMPANY_TZ)
    return f"{date_text(instant.date().isoformat())}, {instant:%H:%M} IST"


def footer(company: str) -> str:
    """Return the closing lines of every email a candidate gets."""
    return (
        f"You receive this email because you applied for a job at {company}. "
        "This is a demo: nothing was sent."
    )


def _unique(*groups: Sequence[Recipient]) -> list[Recipient]:
    seen: dict[uuid.UUID, Recipient] = {}
    for group in groups:
        for recipient in group:
            seen.setdefault(recipient.user_id, recipient)
    return sorted(seen.values(), key=lambda recipient: recipient.user_id)


# Recipients


async def _hr_but_the_asker(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await hr_users(session, payload.get("employee_id"))


async def _asker_and_manager(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_of(session, [payload.get("employee_id"), payload.get("hiring_manager_id")])


async def _manager_and_careers_hr(
    session: AsyncSession, payload: Mapping[str, Any]
) -> list[Recipient]:
    manager = await users_of(session, [payload.get("hiring_manager_id")])
    if payload.get("source") != "careers":
        return manager
    return _unique(manager, await hr_users(session, None))


async def _panel_but_the_actor(
    session: AsyncSession, payload: Mapping[str, Any]
) -> list[Recipient]:
    actor = payload.get("actor_id")
    return await users_of(session, [person for person in payload["panel_ids"] if person != actor])


async def _manager_unless_writer(
    session: AsyncSession, payload: Mapping[str, Any]
) -> list[Recipient]:
    if payload.get("hiring_manager_id") == payload.get("interviewer_id"):
        return []
    return await users_of(session, [payload.get("hiring_manager_id")])


async def _manager(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_of(session, [payload.get("hiring_manager_id")])


async def _manager_and_hr_but_the_actor(
    session: AsyncSession, payload: Mapping[str, Any]
) -> list[Recipient]:
    manager = await users_of(session, [payload.get("hiring_manager_id")])
    return _unique(manager, await hr_users(session, payload.get("actor_id")))


# Words


def _requisition_requested(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} asks to open {payload['title']}",
        body="The job opening waits for HR's decision in the approvals inbox.",
        link=APPROVALS_LINK,
    )


def _requisition_decided(payload: Mapping[str, Any]) -> Wording:
    link = f"/app/recruiting/jobs/{payload['requisition_id']}"
    if payload.get("decision") == "approved":
        return Wording(
            title=f"{payload['title']} is approved and open",
            body="HR approved the job opening, and it takes applications now.",
            link=link,
        )
    note = f" Note: {payload['note']}" if payload.get("note") else ""
    return Wording(
        title=f"{payload['title']} went back to draft",
        body=f"HR sent the job opening back instead of opening it.{note}",
        link=link,
    )


def _application_received(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['candidate_name']} applied for {payload['job_title']}",
        body="The application waits at Applied.",
        link=job_link(payload),
    )


def _interview_scheduled(payload: Mapping[str, Any]) -> Wording:
    candidate = payload["candidate_name"]
    title = (
        f"New time for the interview with {candidate}"
        if payload.get("rescheduled")
        else f"Interview with {candidate} on {when_text(payload['starts_at'])}"
    )
    return Wording(
        title=title,
        body=f"{_kind(payload).capitalize()} for {payload['job_title']}, "
        f"{when_text(payload['starts_at'])}, {MODE_WORDS.get(payload['mode'], '')}.",
        link=interview_link(payload),
    )


def _interview_cancelled(payload: Mapping[str, Any]) -> Wording:
    day = date_text(datetime.fromisoformat(str(payload["starts_at"])).astimezone(COMPANY_TZ).date())
    return Wording(
        title=f"The interview with {payload['candidate_name']} on {day} is cancelled",
        body=str(payload.get("reason") or "It was cancelled."),
        link=interview_link(payload),
    )


def _scorecard_submitted(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['interviewer_name']} submitted a scorecard for "
        f"{payload['candidate_name']}",
        body=f"For {payload['job_title']}.",
        link=job_link(payload),
    )


def _offer_sent(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"The offer to {payload['candidate_name']} for {payload['job_title']} was sent",
        body="HR sent the offer letter, and the candidate's answer is recorded here.",
        link=job_link(payload),
    )


def _offer_decided(payload: Mapping[str, Any]) -> Wording:
    candidate, job = payload["candidate_name"], payload["job_title"]
    match payload.get("decision"):
        case "accepted":
            return Wording(
                title=f"{candidate} accepted the offer for {job}",
                body="HR records the hire from the pipeline.",
                link=job_link(payload),
            )
        case "declined":
            return Wording(
                title=f"{candidate} declined the offer for {job}",
                body="The application stays at Offer: HR makes another offer or closes it.",
                link=job_link(payload),
            )
        case _:
            return Wording(
                title=f"The offer to {candidate} was withdrawn",
                body="The application stays at Offer.",
                link=job_link(payload),
            )


def _kind(payload: Mapping[str, Any]) -> str:
    return KIND_WORDS.get(str(payload.get("kind")), "interview")


# Candidates' emails


async def _acknowledgement(_session: AsyncSession, event: DomainEvent) -> Sequence[ExternalEmail]:
    payload = event.payload
    if not payload.get("candidate_email"):
        return []
    company = payload["company_name"]
    return [
        ExternalEmail(
            to=payload["candidate_email"],
            subject=f"We received your application for {payload['job_title']}",
            body=f"Hello {payload['candidate_name']},\n\n"
            f"Thank you for applying for {payload['job_title']} at {company}. The hiring team "
            "reads every application and will be in touch about the next step.\n\n"
            f"{footer(company)}\n",
        )
    ]


async def _invite(_session: AsyncSession, event: DomainEvent) -> Sequence[ExternalEmail]:
    payload = event.payload
    if not payload.get("candidate_email"):
        return []
    company, job = payload["company_name"], payload["job_title"]
    starts = when_text(payload["starts_at"])
    replaced = "This replaces the time we sent before.\n\n" if payload.get("rescheduled") else ""
    return [
        ExternalEmail(
            to=payload["candidate_email"],
            subject=f"Your interview for {job} at {company}",
            body=f"Hello {payload['candidate_name']},\n\n"
            f"Your {_kind(payload)} for {job} is on {starts}, "
            f"{MODE_WORDS.get(payload['mode'], '')}: {payload.get('where') or ''}.\n\n"
            f"{replaced}The calendar entry below adds it to your calendar.\n\n"
            f"{footer(company)}\n\n{calendar_text(_calendar(payload, cancelled=False))}",
        )
    ]


async def _cancellation(_session: AsyncSession, event: DomainEvent) -> Sequence[ExternalEmail]:
    payload = event.payload
    if not payload.get("candidate_email"):
        return []
    company, job = payload["company_name"], payload["job_title"]
    day = date_text(datetime.fromisoformat(str(payload["starts_at"])).astimezone(COMPANY_TZ).date())
    # The reason stays with the panel: it may say more than a candidate should read here.
    return [
        ExternalEmail(
            to=payload["candidate_email"],
            subject=f"Your interview for {job} on {day} is cancelled",
            body=f"Hello {payload['candidate_name']},\n\n"
            f"Your {_kind(payload)} for {job} at {company} on {when_text(payload['starts_at'])} "
            "is cancelled. The calendar entry below removes it from your calendar.\n\n"
            f"{footer(company)}\n\n{calendar_text(_calendar(payload, cancelled=True))}",
        )
    ]


async def _offer_letter(_session: AsyncSession, event: DomainEvent) -> Sequence[ExternalEmail]:
    payload = event.payload
    if not payload.get("candidate_email"):
        return []
    company = payload["company_name"]
    return [
        ExternalEmail(
            to=payload["candidate_email"],
            subject=f"Your offer from {company}",
            body=f"{payload['letter_md']}\n\n{footer(company)}\n",
        )
    ]


def _calendar(payload: Mapping[str, Any], *, cancelled: bool) -> Invite:
    company = payload["company_name"]
    return Invite(
        interview_id=uuid.UUID(str(payload["interview_id"])),
        sequence=int(payload["sequence"]),
        cancelled=cancelled,
        starts_at=datetime.fromisoformat(str(payload["starts_at"])),
        ends_at=datetime.fromisoformat(str(payload["ends_at"])),
        stamp=datetime.fromisoformat(str(payload["stamp"])),
        summary=f"Interview for {payload['job_title']} at {company}",
        location=str(payload.get("where") or ""),
        organizer_name=str(payload.get("organizer_name") or company),
        organizer_email=str(payload.get("organizer_email") or ""),
        attendee_name=str(payload["candidate_name"]),
        attendee_email=str(payload["candidate_email"]),
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {
    Topic.REQUISITION_REQUESTED: _hr_but_the_asker,
    Topic.REQUISITION_DECIDED: _asker_and_manager,
    Topic.APPLICATION_RECEIVED: _manager_and_careers_hr,
    Topic.INTERVIEW_SCHEDULED: _panel_but_the_actor,
    Topic.INTERVIEW_CANCELLED: _panel_but_the_actor,
    Topic.SCORECARD_SUBMITTED: _manager_unless_writer,
    Topic.OFFER_SENT: _manager,
    Topic.OFFER_DECIDED: _manager_and_hr_but_the_actor,
}
TEXTS: Final[Mapping[Topic, TextRule]] = {
    Topic.REQUISITION_REQUESTED: _requisition_requested,
    Topic.REQUISITION_DECIDED: _requisition_decided,
    Topic.APPLICATION_RECEIVED: _application_received,
    Topic.INTERVIEW_SCHEDULED: _interview_scheduled,
    Topic.INTERVIEW_CANCELLED: _interview_cancelled,
    Topic.SCORECARD_SUBMITTED: _scorecard_submitted,
    Topic.OFFER_SENT: _offer_sent,
    Topic.OFFER_DECIDED: _offer_decided,
}
EXTERNAL_EMAILS: Final[Mapping[Topic, ExternalEmailRule]] = {
    Topic.APPLICATION_RECEIVED: _acknowledgement,
    Topic.INTERVIEW_SCHEDULED: _invite,
    Topic.INTERVIEW_CANCELLED: _cancellation,
    Topic.OFFER_SENT: _offer_letter,
}
