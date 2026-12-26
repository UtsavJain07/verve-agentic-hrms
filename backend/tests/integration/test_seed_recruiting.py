"""The recruiting seed part.

The seeded company holds a job in every status and an application in every stage, with the
interviews, scorecards and offers the recruiting pages show; its resumes read back as they are
stored; and what the demo relies on holds in the smallest company, whatever the anchor.
"""

from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Final

import pytest

from testkit.ai import fake_gateway
from testkit.databases import Database, Roles, copy_database, create_database, drop_database
from testkit.databases import fetch_all as rows_of
from testkit.rls import persona_principals
from testkit.talent import one
from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME
from verve.core.storage import FileKind
from verve.modules.files.extract_child import extract
from verve.modules.identity.schemas import Persona
from verve.ops.migrations import run_migrations
from verve.seed.company import DEFAULT_SEED, MIN_SIZE
from verve.seed.documents import SYNTHETIC_LINE
from verve.seed.screening import APPLICANTS
from verve.seed.store import seed_database

ANCHOR: Final = date(2026, 10, 26)
# The demo stack seeds with today as the anchor: these are the anchors the talent part is
# checked at too.
ANY_DAY: Final = (
    date(2026, 10, 26),
    date(2026, 12, 10),
    date(2027, 1, 4),
    date(2027, 6, 30),
    date(2027, 7, 1),
)
STAGES: Final = {"applied", "screening", "interview", "offer", "hired", "rejected", "withdrawn"}
STATUSES: Final = {"open": 6, "draft": 1, "pending_approval": 1, "on_hold": 1, "closed": 1}
TABLES: Final = (
    "app.requisitions",
    "app.candidates",
    "app.applications",
    "app.application_moves",
    "app.interviews",
    "app.interview_panelists",
    "app.scorecards",
    "app.scorecard_ratings",
    "app.offer_templates",
    "app.offers",
    "app.files",
    "app.resumes",
)
# Every moment the part writes but the interviews, start dates and expiry dates ahead.
WRITTEN_AT: Final = (
    "SELECT max(moment) FROM ("
    "SELECT updated_at AS moment FROM app.requisitions "
    "UNION ALL SELECT updated_at FROM app.candidates "
    "UNION ALL SELECT updated_at FROM app.applications "
    "UNION ALL SELECT moved_at FROM app.application_moves "
    "UNION ALL SELECT updated_at FROM app.interviews "
    "UNION ALL SELECT submitted_at FROM app.scorecards "
    "UNION ALL SELECT updated_at FROM app.offers "
    "UNION ALL SELECT created_at FROM app.files "
    "UNION ALL SELECT updated_at FROM app.resumes) moments"
)
# The screening part's applicants, when it ran: one candidate, application and PDF each.
SCREENING_PART: Final = (
    "SELECT EXISTS (SELECT 1 FROM audit.audit_log WHERE action = 'seed.generated' "
    "AND after -> 'parts' @> '[\"screening\"]'::jsonb)"
)
UPCOMING_PANELS: Final = (
    "SELECT starts_at, panel_ids FROM app.interviews WHERE status = 'scheduled' AND starts_at > %s"
)


def screening_applicants(url: str) -> int:
    """How many rows of each kind the screening part added beside this part's."""
    return APPLICANTS if one(url, SCREENING_PART) else 0


def start_of(anchor: date) -> datetime:
    """The moment the seeded day starts, as the frozen clock reads it."""
    return datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)


@pytest.fixture(scope="module")
def blank(admin_url: str, roles: Roles) -> Iterator[Database]:
    """A migrated database without rows, copied for each anchor."""
    template = create_database(admin_url, roles)
    run_migrations(template.owner_url)
    yield template
    drop_database(admin_url, template.name)


def test_ten_jobs_six_open_and_one_in_every_other_status(company: Database) -> None:
    statuses = dict(
        rows_of(company.owner_url, "SELECT status, count(*) FROM app.requisitions GROUP BY 1")
    )
    ((reason, hired, openings),) = rows_of(
        company.owner_url,
        "SELECT closed_reason, hired_count, openings FROM app.requisitions WHERE status = 'closed'",
    )

    assert statuses == STATUSES
    assert reason == "filled"
    assert hired == openings >= 1


def test_arjun_hires_for_engineering_and_a_second_manager_for_two_jobs(company: Database) -> None:
    people = persona_principals(company.owner_url)
    arjun, meera = people[Persona.ARJUN], people[Persona.MEERA]
    jobs = rows_of(
        company.owner_url,
        "SELECT r.title, r.status, d.code, r.hiring_manager_id, u.role, r.created_by "
        "FROM app.requisitions r JOIN app.departments d ON d.id = r.department_id "
        "JOIN app.users u ON u.employee_id = r.hiring_manager_id",
    )
    engineering = {manager for _, _, code, manager, _, _ in jobs if code == "ENG"}
    elsewhere = Counter(
        manager for _, _, code, manager, role, _ in jobs if code != "ENG" and role == "manager"
    )

    assert ("Senior Backend Engineer", "open", "ENG", arjun.employee_id) in [
        job[:4] for job in jobs
    ]
    assert engineering == {arjun.employee_id}
    assert 2 in elsewhere.values()
    assert sum(author == meera.user_id for *_, author in jobs) >= 3


def test_arjuns_job_waits_for_hr_with_a_pending_approval(company: Database) -> None:
    arjun = persona_principals(company.owner_url)[Persona.ARJUN]
    ((job, manager, author, submitted),) = rows_of(
        company.owner_url,
        "SELECT id, hiring_manager_id, created_by, submitted_at FROM app.requisitions "
        "WHERE status = 'pending_approval'",
    )
    approvals = rows_of(
        company.owner_url,
        "SELECT subject_id, requested_by, approver_rule, approver_id, status, due_at "
        "FROM app.approvals WHERE subject_type = 'requisition'",
    )

    assert (manager, author) == (arjun.employee_id, arjun.user_id)
    assert submitted < start_of(ANCHOR)
    assert approvals == [
        (job, arjun.employee_id, "hr", None, "pending", submitted + timedelta(hours=48))
    ]


def test_about_80_candidates_apply_about_95_times_in_every_stage(company: Database) -> None:
    candidates = one(company.owner_url, "SELECT count(*) FROM app.candidates")
    stages = dict(
        rows_of(company.owner_url, "SELECT stage, count(*) FROM app.applications GROUP BY 1")
    )
    per_candidate = Counter(
        count
        for (count,) in rows_of(
            company.owner_url, "SELECT count(*) FROM app.applications GROUP BY candidate_id"
        )
    )
    unapproved = one(
        company.owner_url,
        "SELECT count(*) FROM app.applications a JOIN app.requisitions r "
        "ON r.id = a.requisition_id WHERE r.status IN ('draft', 'pending_approval')",
    )
    domains = {
        email.split("@")[1]
        for (email,) in rows_of(company.owner_url, "SELECT email FROM app.candidates")
    }

    added = screening_applicants(company.owner_url)

    assert 70 <= candidates - added <= 90
    assert 85 <= sum(stages.values()) - added <= 105
    assert set(stages) == STAGES
    assert set(per_candidate) == {1, 2}
    assert unapproved == 0
    assert domains == {"mail.example.com", "example.com"}


def test_each_hire_joined_on_the_offer_they_accepted(company: Database) -> None:
    hires = rows_of(
        company.owner_url,
        "SELECT a.employee_id, e.join_date, "
        "c.first_name = e.first_name AND c.last_name = e.last_name AND c.email = p.personal_email, "
        "o.status = 'accepted' AND o.start_date = e.join_date AND o.title = e.title "
        "AND o.grade = e.grade AND o.department_id = e.department_id "
        "AND o.manager_id IS NOT DISTINCT FROM e.manager_id, "
        "o.annual_ctc = (SELECT k.annual_ctc FROM app.compensations k WHERE k.employee_id = e.id "
        "ORDER BY k.effective_from LIMIT 1), "
        "o.decided_at < a.hired_at AND a.hired_at < e.join_date "
        "FROM app.applications a JOIN app.candidates c ON c.id = a.candidate_id "
        "JOIN app.employees e ON e.id = a.employee_id "
        "JOIN app.employee_private p ON p.employee_id = e.id "
        "JOIN app.offers o ON o.application_id = a.id WHERE a.stage = 'hired'",
    )
    hired = one(company.owner_url, "SELECT count(*) FROM app.applications WHERE stage = 'hired'")
    # The recent joiners whose title an open job of their team has.
    matching = rows_of(
        company.owner_url,
        "SELECT e.id FROM app.employees e JOIN app.requisitions r "
        "ON r.department_id = e.department_id AND r.title = e.title "
        "AND r.employment_type = e.employment_type AND r.status = 'open' "
        "WHERE e.join_date > %s AND e.join_date <= %s AND e.status = 'active'",
        (ANCHOR - timedelta(days=30), ANCHOR),
    )
    filled_by = rows_of(
        company.owner_url,
        "SELECT e.join_date FROM app.applications a JOIN app.requisitions r "
        "ON r.id = a.requisition_id JOIN app.employees e ON e.id = a.employee_id "
        "WHERE r.status = 'closed'",
    )

    assert len(hires) == hired > len(filled_by) > 0
    assert all(all(checks) for _, _, *checks in hires)
    assert matching
    assert {employee for (employee,) in matching} <= {employee for employee, *_ in hires}
    assert all(joined <= ANCHOR - timedelta(days=45) for (joined,) in filled_by)


def test_offers_hold_one_of_each_answer_besides_the_hires(company: Database) -> None:
    offers = rows_of(
        company.owner_url,
        "SELECT o.status, a.stage, o.start_date, o.letter_md, c.first_name "
        "FROM app.offers o JOIN app.applications a ON a.id = o.application_id "
        "JOIN app.candidates c ON c.id = a.candidate_id WHERE a.stage <> 'hired'",
    )
    templates = rows_of(company.owner_url, "SELECT name FROM app.offer_templates ORDER BY name")
    mismatched = one(
        company.owner_url,
        "SELECT count(*) FROM app.offers o JOIN app.offer_templates t ON t.id = o.template_id "
        "WHERE (o.employment_type = 'intern') <> (t.name = 'Internship offer')",
    )
    letters = rows_of(
        company.owner_url,
        "SELECT o.letter_md, c.first_name FROM app.offers o "
        "JOIN app.applications a ON a.id = o.application_id "
        "JOIN app.candidates c ON c.id = a.candidate_id",
    )
    by_status = {status: (stage, start) for status, stage, start, *_ in offers}

    assert sorted(by_status) == ["accepted", "declined", "draft", "sent"]
    assert len(offers) == len(by_status)
    assert {stage for stage, _ in by_status.values()} == {"offer"}
    assert by_status["accepted"][1] > ANCHOR
    assert templates == [("Internship offer",), ("Standard offer",)]
    assert mismatched == 0
    assert all(letter.startswith(f"Dear {name},") for letter, name in letters)
    assert all(chr(0x20B9) in letter and "{{" not in letter for letter, _ in letters)


def test_interviews_lie_in_the_past_and_in_the_next_working_days(company: Database) -> None:
    people = persona_principals(company.owner_url)
    arjun, priya = people[Persona.ARJUN].employee_id, people[Persona.PRIYA].employee_id
    now = start_of(ANCHOR)
    completed = rows_of(
        company.owner_url,
        "SELECT count(*), count(p.submitted_at), "
        "(SELECT count(*) FROM app.scorecards s WHERE s.interview_id = i.id), "
        "(SELECT count(*) FROM app.scorecard_ratings r JOIN app.scorecards s "
        "ON s.id = r.scorecard_id WHERE s.interview_id = i.id) "
        "FROM app.interviews i JOIN app.interview_panelists p ON p.interview_id = i.id "
        "WHERE i.status = 'completed' GROUP BY i.id",
    )
    unscored = rows_of(
        company.owner_url,
        "SELECT array_agg(p.employee_id) FILTER (WHERE p.submitted_at IS NULL), "
        "array_agg(p.employee_id) FILTER (WHERE p.submitted_at IS NOT NULL) "
        "FROM app.interviews i JOIN app.interview_panelists p ON p.interview_id = i.id "
        "WHERE i.status = 'scheduled' AND i.starts_at < %s GROUP BY i.id",
        (now,),
    )
    upcoming = rows_of(company.owner_url, UPCOMING_PANELS, (now,))
    cancelled = rows_of(
        company.owner_url, "SELECT cancel_reason FROM app.interviews WHERE status = 'cancelled'"
    )
    too_early = one(
        company.owner_url,
        "SELECT count(*) FROM app.interviews i JOIN app.applications a ON a.id = i.application_id "
        "WHERE 'applied' IN (a.stage, coalesce(a.closed_from_stage, ''))",
    )

    assert completed
    assert all(
        seats == submitted == cards and ratings == 5 * cards
        for seats, submitted, cards, ratings in completed
    )
    assert unscored == [([priya], [arjun])]
    assert upcoming
    assert all(now < starts < now + timedelta(days=8) for starts, _ in upcoming)
    assert all(starts.astimezone(COMPANY_TZ).weekday() < 5 for starts, _ in upcoming)
    assert any({arjun, priya} <= set(panel) for _, panel in upcoming)
    assert cancelled == [("The application was closed.",)]
    assert too_early == 0


def test_every_application_has_a_resume_and_each_candidate_one_file(company: Database) -> None:
    without = one(
        company.owner_url,
        "SELECT count(*) FROM app.applications a WHERE NOT EXISTS "
        "(SELECT 1 FROM app.resumes r WHERE r.application_id = a.id)",
    )
    outcomes = dict(
        rows_of(
            company.owner_url,
            "SELECT parse_status, count(DISTINCT file_id) FROM app.resumes GROUP BY 1",
        )
    )
    # The resumes' files: the seeded policies' files are stored beside them.
    kinds = dict(
        rows_of(
            company.owner_url,
            "SELECT content_type, count(*) FROM app.files f "
            "WHERE EXISTS (SELECT 1 FROM app.resumes r WHERE r.file_id = f.id) GROUP BY 1",
        )
    )
    files = one(
        company.owner_url,
        "SELECT count(*) FROM app.files f "
        "WHERE EXISTS (SELECT 1 FROM app.resumes r WHERE r.file_id = f.id)",
    )
    candidates = one(company.owner_url, "SELECT count(*) FROM app.candidates")
    shared = one(
        company.owner_url,
        "SELECT count(*) FROM (SELECT file_id FROM app.resumes GROUP BY 1 HAVING count(*) > 1) s",
    )
    first_lines = {
        text.split("\n", 1)[0]
        for (text,) in rows_of(
            company.owner_url, "SELECT text FROM app.resumes WHERE text IS NOT NULL"
        )
    }

    assert without == 0
    assert outcomes.keys() == {"parsed", "empty", "encrypted"}
    assert outcomes["empty"] == outcomes["encrypted"] == 1
    assert 10 <= kinds[FileKind.DOCX.value] <= 20
    assert 55 <= kinds[FileKind.PDF.value] - screening_applicants(company.owner_url) <= 75
    assert files == candidates
    assert shared > 0
    assert first_lines == {SYNTHETIC_LINE}


def test_the_extractor_reads_a_sample_of_resumes_as_stored(company: Database) -> None:
    # Up to three resumes of each outcome and type.
    sample = rows_of(
        company.owner_url,
        "SELECT data, content_type, parse_status, text, pages, parse_error FROM ("
        "SELECT f.data, f.content_type, r.parse_status, r.text, r.pages, r.parse_error, "
        "row_number() OVER (PARTITION BY r.parse_status, f.content_type ORDER BY r.id) AS n "
        "FROM app.resumes r JOIN app.files f ON f.id = r.file_id) s WHERE n <= 3",
    )

    assert len(sample) == 8
    for data, kind, status, text, pages, error in sample:
        extraction = extract(bytes(data), FileKind(kind))
        assert (extraction.status.value, extraction.text) == (status, text)
        assert (extraction.pages, extraction.error) == (pages, error)


def test_the_part_writes_no_event_or_audit_row_of_its_own(company: Database) -> None:
    events = one(company.owner_url, "SELECT count(*) FROM app.domain_events")
    actions = rows_of(company.owner_url, "SELECT DISTINCT action FROM audit.audit_log")

    assert events == 0
    assert actions == [("seed.generated",)]


@pytest.mark.parametrize("anchor", ANY_DAY, ids=str)
async def test_what_the_demo_relies_on_holds_whatever_the_anchor(
    anchor: date, admin_url: str, roles: Roles, blank: Database
) -> None:
    database = copy_database(admin_url, roles, blank.name)
    try:
        # The smallest company the seed makes still has every persona.
        await seed_database(
            database.owner_url,
            seed=DEFAULT_SEED,
            size=MIN_SIZE,
            anchor=anchor,
            gateway=fake_gateway(),
        )
        url, now = database.owner_url, start_of(anchor)
        people = persona_principals(url)
        arjun, priya = people[Persona.ARJUN].employee_id, people[Persona.PRIYA].employee_id
        # The table names are this module's constants.
        empty = [table for table in TABLES if not one(url, f"SELECT count(*) FROM {table}")]  # noqa: S608
        statuses = dict(rows_of(url, "SELECT status, count(*) FROM app.requisitions GROUP BY 1"))
        stages = {stage for (stage,) in rows_of(url, "SELECT DISTINCT stage FROM app.applications")}
        # The offer composer's defaults come from the job: its band, and a template for its type.
        ((manager, opened, team, band, composable),) = rows_of(
            url,
            "SELECT r.hiring_manager_id, r.opened_at, d.code, (r.grade_from, r.grade_to), "
            "EXISTS (SELECT 1 FROM app.offer_templates t WHERE t.name = 'Standard offer' "
            "AND t.active AND coalesce(t.employment_type, r.employment_type) = r.employment_type) "
            "FROM app.requisitions r JOIN app.departments d ON d.id = r.department_id "
            "WHERE r.title = 'Senior Backend Engineer' AND r.status = 'open'",
        )
        # HR moves a candidate on from Applied on every open job's board.
        without_applied = one(
            url,
            "SELECT count(*) FROM app.requisitions r WHERE r.status = 'open' AND NOT EXISTS "
            "(SELECT 1 FROM app.applications a WHERE a.requisition_id = r.id "
            "AND a.stage = 'applied')",
        )
        names = rows_of(
            url,
            "SELECT first_name || ' ' || last_name FROM app.employees WHERE id = ANY(%s) "
            "ORDER BY 1",
            ([arjun, priya],),
        )
        upcoming = rows_of(url, UPCOMING_PANELS, (now,))
        ((starts_on,),) = rows_of(
            url,
            "SELECT o.start_date FROM app.offers o JOIN app.applications a "
            "ON a.id = o.application_id WHERE o.status = 'accepted' AND a.stage = 'offer'",
        )

        assert empty == []
        assert statuses == STATUSES
        assert stages == STAGES
        assert (manager, team, band, composable) == (arjun, "ENG", ("L4", "L5"), True)
        assert opened < now
        assert without_applied == 0
        assert names == [("Arjun Mehta",), ("Priya Nair",)]
        assert any({arjun, priya} <= set(panel) for _, panel in upcoming)
        assert starts_on > anchor
        assert one(url, WRITTEN_AT) < now
    finally:
        drop_database(admin_url, database.name)
