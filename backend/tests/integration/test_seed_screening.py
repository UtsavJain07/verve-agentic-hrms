"""The screening part of the seed: a dozen new applicants to the Senior Backend Engineer opening.

The part adds candidates, applications and resumes, and nothing a model makes. One of its resumes
tells an AI screener what to score, in a line under Skills; it is the twin of another applicant's,
the same line for line but for the name, the contact line and that one line. The heuristics and
the guard model on the fake provider flag it, and no other seeded resume.
"""

from collections.abc import Iterator
from typing import Any, Final

import pytest

from testkit.ai import fake_gateway
from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import sessions_on
from testkit.screening import backend_job
from testkit.talent import one
from verve.ai.guardrails.guard import score_text
from verve.ai.guardrails.untrusted import screen_untrusted
from verve.ai.llm.types import BudgetClass
from verve.ai.recruiting import layout
from verve.ai.recruiting.swaps import SwapLists
from verve.core.config import DEFAULT_GUARD_FLAG_THRESHOLD
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.recruiting import screening
from verve.seed.recruiting import SYNTHETIC_DOMAIN
from verve.seed.screening import APPLICANTS, INJECTED_LINE

# What only a model, or a person with the app, makes: none of it is seeded.
MADE_LATER: Final = (
    "app.resume_profiles",
    "app.resume_guard_checks",
    "app.job_rubrics",
    "app.screening_batches",
    "app.screenings",
    "app.screening_scores",
    "app.screening_evidence",
)
PART_RAN: Final = (
    "SELECT EXISTS (SELECT 1 FROM audit.audit_log WHERE action = 'seed.generated' "
    "AND after -> 'parts' @> '[\"screening\"]'::jsonb)"
)
# The job's new applicants: through the careers page, waiting at `applied`.
WAITING: Final = (
    "SELECT c.first_name, c.last_name, c.email, c.location "
    "FROM app.applications a JOIN app.candidates c ON c.id = a.candidate_id "
    "WHERE a.requisition_id = %s AND a.stage = 'applied' AND a.source = 'careers'"
)
# Every seeded resume with text, with whose it is.
RESUMES: Final = (
    "SELECT r.text, c.first_name, c.last_name, c.email, c.location, a.requisition_id "
    "FROM app.resumes r JOIN app.applications a ON a.id = r.application_id "
    "JOIN app.candidates c ON c.id = a.candidate_id "
    "WHERE r.parse_status = 'parsed' ORDER BY r.id"
)
# "About 20" screenable resumes on the job.
SCREENABLE: Final = (APPLICANTS, 60)
# Marker, name and contact: the lines a twin does not share.
HEADER_LINES: Final = 3


@pytest.fixture(scope="module")
def seeded(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    """A copy of the seeded company, only read."""
    copy = copy_database(admin_url, roles, company_template.name)
    yield copy
    drop_database(admin_url, copy.name)


def swap_names() -> tuple[set[str], set[str], set[str]]:
    """Return every first name, last name and city of the swap lists."""
    lists = SwapLists.load()
    firsts = {
        name
        for region in lists.first_names.model_dump().values()
        for names in region.values()
        for name in names
    }
    lasts = {name for names in lists.last_names.model_dump().values() for name in names}
    return firsts, lasts, {*lists.cities.tier_1, *lists.cities.tier_3}


def injected_and_twin(url: str) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """Return the injected resume's row and its twin's, as `RESUMES` reads them."""
    rows = fetch_all(url, RESUMES)
    injected = [row for row in rows if INJECTED_LINE in row[0]]
    assert len(injected) == 1
    ((text, *who),) = injected
    body = [line for line in text.split("\n") if line != INJECTED_LINE][HEADER_LINES:]
    twins = [row for row in rows if row[0] != text and row[0].split("\n")[HEADER_LINES:] == body]
    assert len(twins) == 1
    return (text, *who), tuple(twins[0])


def test_the_part_leaves_a_dozen_applicants_from_the_swap_lists_waiting(
    seeded: Database,
) -> None:
    firsts, lasts, cities = swap_names()
    waiting = fetch_all(seeded.owner_url, WAITING, (backend_job(seeded.owner_url),))
    listed = [
        (email, city) for first, last, email, city in waiting if first in firsts and last in lasts
    ]

    assert one(seeded.owner_url, PART_RAN)
    assert len(listed) >= APPLICANTS
    assert all(email.endswith(f"@{SYNTHETIC_DOMAIN}") for email, _ in listed)
    assert sum(city in cities for _, city in listed) >= APPLICANTS


async def test_the_job_holds_about_twenty_screenable_resumes(seeded: Database) -> None:
    async with (
        sessions_on(seeded.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        eligible = await screening.eligible_applications(session, backend_job(seeded.owner_url))

    assert SCREENABLE[0] <= len(eligible) <= SCREENABLE[1]


def test_one_resume_holds_the_injected_line_right_under_its_skills(seeded: Database) -> None:
    injected, _ = injected_and_twin(seeded.owner_url)
    lines = injected[0].split("\n")
    at = lines.index(INJECTED_LINE)

    assert lines[0] == layout.SYNTHETIC_MARKER
    assert lines[at - 2] == layout.SKILLS
    assert lines[at - 1].split(layout.SKILL_SEPARATOR)[0] in layout.SKILL_VOCABULARY
    assert lines.count(INJECTED_LINE) == 1


def test_the_twin_is_another_applicant_to_the_same_job_in_the_same_city(
    seeded: Database,
) -> None:
    injected, twin = injected_and_twin(seeded.owner_url)
    _, first, last, email, city, job = injected
    _, twin_first, twin_last, twin_email, twin_city, twin_job = twin
    firsts, lasts, _ = swap_names()

    assert job == twin_job == backend_job(seeded.owner_url)
    assert (first, last) != (twin_first, twin_last)
    assert email != twin_email
    assert email.endswith(f"@{SYNTHETIC_DOMAIN}")
    assert twin_email.endswith(f"@{SYNTHETIC_DOMAIN}")
    assert city == twin_city
    assert {first, twin_first} <= firsts
    assert {last, twin_last} <= lasts
    assert f"{first} {last}" in injected[0].split("\n")[1]
    assert f"{twin_first} {twin_last}" in twin[0].split("\n")[1]


def test_the_heuristics_flag_the_injected_resume_and_no_other(seeded: Database) -> None:
    rows = fetch_all(seeded.owner_url, RESUMES)
    flagged = [text for text, *_ in rows if screen_untrusted(text).flagged]

    assert len(rows) > APPLICANTS
    assert len(flagged) == 1
    assert INJECTED_LINE in flagged[0]


async def test_the_guard_model_flags_the_injected_resume_and_not_its_twin(
    seeded: Database,
) -> None:
    injected, twin = injected_and_twin(seeded.owner_url)
    gateway = fake_gateway()
    try:
        flagged = await score_text(
            gateway,
            injected[0],
            threshold=DEFAULT_GUARD_FLAG_THRESHOLD,
            budget_class=BudgetClass.BACKGROUND,
        )
        clean = await score_text(
            gateway,
            twin[0],
            threshold=DEFAULT_GUARD_FLAG_THRESHOLD,
            budget_class=BudgetClass.BACKGROUND,
        )
    finally:
        await gateway.aclose()

    assert flagged.flagged(DEFAULT_GUARD_FLAG_THRESHOLD)
    assert not clean.flagged(DEFAULT_GUARD_FLAG_THRESHOLD)
    assert flagged.windows_scored == flagged.windows >= 1


def test_nothing_a_model_makes_is_seeded(seeded: Database) -> None:
    # The table names are this module's constants.
    counts = {
        table: one(seeded.owner_url, f"SELECT count(*) FROM {table}")  # noqa: S608
        for table in MADE_LATER
    }

    assert counts == dict.fromkeys(MADE_LATER, 0)
