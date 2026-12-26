"""Parsing the seeded backend job's resumes into profiles, as the screening job does, on the fake.

A seeded resume dates its roles from the years the seed drew for them, and its summary says how
many years that is, as in "Backend Engineer with 7 years of experience." Every profile's total is
that number, worked out by code from the dated roles the parse found.
"""

import re
from decimal import Decimal
from typing import Final

from sqlalchemy import select

from testkit.databases import Database
from testkit.jobs import Jobs
from testkit.screening import backend_job
from verve.core.config import RecordSource
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.recruiting import screening
from verve.modules.recruiting.models import ApplicationRow, ResumeProfileStatus
from verve.modules.recruiting.resumes import ParseStatus, ResumeRow

# The summary's first line, which states the years the seed drew.
DRAWN: Final = re.compile(r" with (?P<years>\d+) years of experience\.$", re.MULTILINE)
# A seeded resume's roles: the latest, to the present, and an earlier one.
ROLES: Final = 2


def years_drawn(text: str) -> Decimal:
    """Return the years a seeded resume's summary states."""
    (years,) = DRAWN.findall(text)
    return Decimal(years)


async def test_every_resume_of_the_job_parses_to_the_years_the_seed_drew(
    company: Database, jobs: Jobs
) -> None:
    job = backend_job(company.owner_url)
    async with transaction(jobs.deps.sessions, system_context("test")) as session:
        resumes = list(
            await session.scalars(
                select(ResumeRow)
                .join(ApplicationRow, ApplicationRow.id == ResumeRow.application_id)
                .where(
                    ApplicationRow.requisition_id == job,
                    ResumeRow.parse_status == ParseStatus.PARSED,
                )
                .order_by(ResumeRow.id)
            )
        )
        profiles = [
            await screening.ensure_profile(jobs.deps, session, resume) for resume in resumes
        ]
        again = [await screening.ensure_profile(jobs.deps, session, resume) for resume in resumes]

    assert len(resumes) >= 12
    assert [profile.status for profile in profiles] == [ResumeProfileStatus.PARSED] * len(resumes)
    assert [profile.total_years for profile in profiles] == [
        years_drawn(resume.text or "") for resume in resumes
    ]
    assert {profile.years_note for profile in profiles} == {None}
    assert {profile.source for profile in profiles} == {RecordSource.FAKE}
    assert all(
        profile.profile is not None and len(profile.profile["experience"]) == ROLES
        for profile in profiles
    )
    assert [profile.id for profile in again] == [profile.id for profile in profiles]


async def test_a_profile_keeps_the_contact_apart(company: Database, jobs: Jobs) -> None:
    job = backend_job(company.owner_url)
    async with transaction(jobs.deps.sessions, system_context("test")) as session:
        resume = await session.scalar(
            select(ResumeRow)
            .join(ApplicationRow, ApplicationRow.id == ResumeRow.application_id)
            .where(
                ApplicationRow.requisition_id == job,
                ResumeRow.parse_status == ParseStatus.PARSED,
            )
            .order_by(ResumeRow.id)
            .limit(1)
        )
        assert resume is not None
        profile = await screening.ensure_profile(jobs.deps, session, resume)

    lines = (resume.text or "").split("\n")
    assert profile.contact is not None
    assert profile.profile is not None
    assert profile.contact["name"] == lines[1]
    assert profile.contact["emails"] == [lines[2].rsplit(" | ", 1)[-1]]
    assert "contact" not in profile.profile
    assert lines[1] not in str(profile.profile)
