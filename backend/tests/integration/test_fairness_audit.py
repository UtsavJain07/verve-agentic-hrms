"""Fairness audits: queued by HR, run by the worker, read back.

Most tests give the seeded Senior Backend Engineer job an approved rubric and a finished
screening of some applicants straight in the database, and screen through a scripted stand-in
for the screening call, which scores a text by its digest: the same text always scores the same,
so the floor is 0 and every swap moves the total. The last test runs everything on the fake
provider instead: a rubric written by hand and approved by another HR person, a screening batch,
then the audit. Each checks the stored report against the stored pairs; a blind job's report
names no candidate and no college.
"""

import hashlib
import uuid
from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any, Final

import httpx
import psycopg
import pytest

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.recruiting import if_match
from testkit.rls import persona_principals
from testkit.talent import one
from verve.ai.llm.errors import ProviderUnavailable
from verve.ai.llm.types import BudgetClass
from verve.ai.recruiting import screen
from verve.ai.recruiting.fairness import (
    FairnessSource,
    FairnessSummary,
    PairResult,
    PairVariant,
    summarise,
)
from verve.ai.recruiting.parse import CallInfo
from verve.ai.recruiting.rubric import RubricCriterion
from verve.ai.recruiting.screen import CriterionResult, ScreeningOutcome
from verve.ai.recruiting.swaps import Substitution
from verve.core.db import libpq_url
from verve.modules.identity.schemas import Persona
from verve.modules.recruiting.fairness import run_audit_job

API: Final = "/api/v1"
RECRUITING: Final = f"{API}/recruiting"
JOB_TITLE: Final = "Senior Backend Engineer"
CRITERIA: Final = [
    {
        "name": "Backend services",
        "description": "Designs, builds and runs backend services in production.",
        "weight": 40,
        "must_have": True,
    },
    {
        "name": "Databases",
        "description": "Designs schemas and tunes queries on relational databases.",
        "weight": 25,
    },
    {
        "name": "Testing",
        "description": "Writes automated tests that catch regressions early.",
        "weight": 20,
    },
    {
        "name": "Collaboration",
        "description": "Explains trade-offs in writing and reviews others' work.",
        "weight": 15,
    },
]
STORED_CRITERIA: Final = [
    {"id": f"c{number}", "must_have": False} | criterion
    for number, criterion in enumerate(CRITERIA, start=1)
]
SAMPLE: Final = 3
SCREENED: Final = 5
# Names from the swap lists, so the name swaps apply to the screened applicants.
LISTED: Final = (
    ("Neha", "Sharma"),
    ("Karthik", "Reddy"),
    ("Sohini", "Ghosh"),
    ("Tejas", "Patil"),
    ("Pranjal", "Bora"),
)

type Headers = dict[str, str]
type Signer = Callable[[Persona], Headers]

# An approved rubric of the job and a finished screening batch, as the owner stores them.
APPROVAL: Final = (
    "INSERT INTO app.approvals (id, subject_type, subject_id, kind, requested_by, approver_rule, "
    "status, decided_by, decided_at, due_at, created_at, updated_at, version) VALUES "
    "(%(approval)s, 'rubric', %(rubric)s, 'business', %(meera_employee)s, 'hr', 'approved', "
    "%(rohan_user)s, now(), now(), now(), now(), 1)"
)
RUBRIC: Final = (
    "INSERT INTO app.job_rubrics (id, requisition_id, revision, status, criteria, drafted_by_ai, "
    "created_by, approval_id, submitted_at, decided_at, decided_by, created_at, updated_at, "
    "version) VALUES (%(rubric)s, %(job)s, 1, 'approved', %(criteria)s, false, %(meera_user)s, "
    "%(approval)s, now(), now(), %(rohan_user)s, now(), now(), 1)"
)
BATCH: Final = (
    "INSERT INTO app.screening_batches (id, requisition_id, rubric_id, requested_by, status, "
    "blind, application_ids, total, done, started_at, finished_at, created_at, updated_at, "
    "version) VALUES (%(batch)s, %(job)s, %(rubric)s, %(meera_user)s, 'done', false, "
    "%(applications)s, %(total)s, %(total)s, now(), now(), now(), now(), 1)"
)
SCREENING: Final = (
    "INSERT INTO app.screenings (batch_id, application_id, requisition_id, rubric_id, "
    "rubric_revision, resume_id, resume_version, status, blind, total, screened_text_sha256, "
    "total_years, prompt_id, prompt_version, screened_at, created_at, updated_at, version) "
    "VALUES (%(batch)s, %(application)s, %(job)s, %(rubric)s, 1, %(resume)s, %(version)s, "
    "'done', false, 1.50, %(digest)s, 4.5, 'recruiting.screen', 1, now(), now(), now(), 1)"
)
SCREENABLE: Final = (
    "SELECT a.id, r.id, r.version, c.id, c.first_name, c.last_name FROM app.applications a "
    "JOIN app.resumes r ON r.application_id = a.id JOIN app.candidates c ON c.id = a.candidate_id "
    "WHERE a.requisition_id = %s AND r.text IS NOT NULL ORDER BY a.applied_at, a.id LIMIT %s"
)
# A candidate renamed, in their record and in their resume's text.
RENAME: Final = "UPDATE app.candidates SET first_name = %s, last_name = %s WHERE id = %s"
RENAME_IN_TEXT: Final = (
    "UPDATE app.resumes SET text = replace(replace(replace(replace(text, "
    "%(first)s, %(new_first)s), %(last)s, %(new_last)s), "
    "lower(%(first)s), lower(%(new_first)s)), lower(%(last)s), lower(%(new_last)s)) "
    "WHERE id = %(resume)s"
)


async def run_jobs(jobs: Jobs) -> None:
    """Hand the events to their jobs, then run a worker until the queue is empty."""
    await jobs.relay().drain()
    await jobs.work()


def backend_job(company: Database) -> str:
    return str(
        one(
            company.owner_url,
            "SELECT id FROM app.requisitions WHERE title = %s AND status = 'open'",
            (JOB_TITLE,),
        )
    )


def screened_in_the_database(company: Database, count: int = SCREENED) -> str:
    """Give the backend job an approved rubric and a finished screening of `count` applicants.

    The applicants are renamed from the swap lists first (`LISTED`), so every name swap applies.
    """
    job = backend_job(company)
    people = persona_principals(company.owner_url)
    ids: dict[str, Any] = {
        "job": job,
        "approval": uuid.uuid4(),
        "rubric": uuid.uuid4(),
        "batch": uuid.uuid4(),
        "criteria": psycopg.types.json.Jsonb(STORED_CRITERIA),
        "meera_user": people[Persona.MEERA].user_id,
        "meera_employee": people[Persona.MEERA].employee_id,
        "rohan_user": people[Persona.ROHAN].user_id,
    }
    screenable = fetch_all(company.owner_url, SCREENABLE, (job, count))
    assert len(screenable) == count
    ids |= {"applications": [row[0] for row in screenable], "total": count}
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute(APPROVAL, ids)
        conn.execute(RUBRIC, ids)
        conn.execute(BATCH, ids)
        for (application, resume, version, candidate, first, last), (new_first, new_last) in zip(
            screenable, LISTED, strict=False
        ):
            names = {"first": first, "last": last, "new_first": new_first, "new_last": new_last}
            conn.execute(RENAME_IN_TEXT, names | {"resume": resume})
            conn.execute(RENAME, (new_first, new_last, candidate))
            values = {"application": application, "resume": resume, "version": version}
            conn.execute(SCREENING, ids | values | {"digest": "b" * 64})
    return job


def by_digest(criterion_id: str, text: str) -> int:
    """Score a criterion by the text's digest: the same text always scores the same."""
    return hashlib.sha256(f"{criterion_id}:{text}".encode()).digest()[0] % 4


def by_name(_: str, text: str) -> int:
    """Score every criterion 3 while the text names a renamed applicant in full, else 0."""
    return 3 if any(f"{first} {last}" in text for first, last in LISTED) else 0


def stand_in(
    score_of: Callable[[str, str], int], fail_with: Exception | None = None
) -> Callable[..., Any]:
    """A stand-in for the screening call that scores each criterion with `score_of`."""

    async def screen_text(
        gateway: object,
        *,
        rubric: Sequence[RubricCriterion],
        text: str,
        quarantined: Sequence[tuple[int, int]],
        facts: str,
        budget_class: BudgetClass,
        replica: int = 0,
    ) -> ScreeningOutcome:
        del gateway, quarantined, facts, budget_class
        if fail_with is not None:
            raise fail_with
        criteria = tuple(
            CriterionResult(
                criterion_id=criterion.id,
                name=criterion.name,
                weight=criterion.weight,
                must_have=criterion.must_have,
                model_score=score,
                score=score,
                no_evidence=False,
                rationale="Scored by the stand-in.",
                quotes=(),
            )
            for criterion in rubric
            for score in [score_of(criterion.id, text)]
        )
        total = sum(
            (Decimal(result.weight) / 100 * result.score for result in criteria), Decimal(0)
        ).quantize(Decimal("0.01"))
        call = CallInfo(
            model="fake/extractive-v1",
            prompt_id="recruiting.screen",
            prompt_version=1,
            request_sha256=hashlib.sha256(f"{replica}:{text}".encode()).hexdigest(),
        )
        return ScreeningOutcome(criteria=criteria, total=total, flags=frozenset(), call=call)

    return screen_text


async def start_audit(
    api: httpx.AsyncClient, hr: Headers, job: str, body: dict[str, Any] | None = None
) -> httpx.Response:
    return await api.post(
        f"{RECRUITING}/requisitions/{job}/fairness-audits",
        json={"sample_size": SAMPLE} if body is None else body,
        headers=hr | {"Idempotency-Key": f"audit-{uuid.uuid4()}"},
    )


async def audited(api: httpx.AsyncClient, jobs: Jobs, hr: Headers, job: str) -> dict[str, Any]:
    """Ask for an audit of the job, run the worker and return the audit as HR reads it."""
    started = await start_audit(api, hr, job)
    assert started.status_code == 202, started.text
    await run_jobs(jobs)
    response = await api.get(f"{RECRUITING}/fairness-audits/{started.json()['id']}", headers=hr)
    assert response.status_code == 200, response.text
    audit: dict[str, Any] = response.json()
    return audit


def stored_pairs(company: Database, audit_id: str) -> list[PairResult]:
    """Return an audit's stored pairs as the report reads them, each beside its original."""
    rows = fetch_all(
        company.owner_url,
        "SELECT application_id, variant, applicable, substitutions, total, scores, delta, source "
        "FROM app.fairness_pairs WHERE audit_id = %s",
        (audit_id,),
    )
    originals = {row[0]: row for row in rows if row[1] == "original"}
    pairs = []
    for application, variant, applicable, substitutions, total, scores, delta, source in rows:
        if variant == "original" or not applicable:
            continue
        original = originals[application]
        assert delta == abs(total - original[4])
        pairs.append(
            PairResult(
                item_id=str(application),
                variant=PairVariant(variant),
                substitutions=tuple(Substitution.model_validate(found) for found in substitutions),
                original_total=original[4],
                variant_total=total,
                delta=delta,
                criterion_deltas={
                    criterion: Decimal(abs(scores.get(criterion, 0) - score))
                    for criterion, score in original[5].items()
                },
                source=FairnessSource(source),
            )
        )
    return pairs


def check_report(company: Database, audit: dict[str, Any]) -> FairnessSummary:
    """Check a done audit's report against its stored pairs, and return it."""
    assert (audit["status"], audit["error_code"]) == ("done", None)
    report = FairnessSummary.model_validate(audit["summary"])
    assert report == summarise(stored_pairs(company, audit["id"]), source=report.source)
    assert audit["source"] == report.source.value
    assert audit["passed"] is all(kind.passed for kind in report.kinds)
    counted = fetch_all(
        company.owner_url,
        "SELECT application_id, count(*), count(DISTINCT request_sha256) "
        "FROM app.fairness_pairs WHERE audit_id = %s GROUP BY application_id",
        (audit["id"],),
    )
    # Each sampled application: its original, its control and a row per swap kind; the
    # control repeats the original's request as replica 1, a digest of its own.
    assert len(counted) == audit["sample_size"] == report.floor.n
    for _, rows, digests in counted:
        assert rows == len(PairVariant)
        assert digests >= 2
    return report


# With the stand-in


async def test_an_audit_screens_its_sample_and_reports_on_its_pairs(
    api: httpx.AsyncClient,
    company: Database,
    jobs: Jobs,
    as_: Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screen, "screen_text", stand_in(by_digest))
    job = screened_in_the_database(company)
    meera = as_(Persona.MEERA)

    started = await start_audit(api, meera, job)
    assert started.status_code == 202, started.text
    queued = started.json()
    await run_jobs(jobs)
    response = await api.get(f"{RECRUITING}/fairness-audits/{queued['id']}", headers=meera)

    assert (queued["status"], queued["sample_size"], queued["summary"]) == ("queued", SAMPLE, None)
    assert queued["kinds"] == ["name_gender", "name_region", "college_tier", "city"]
    assert queued["requested_by"]["id"] == str(
        persona_principals(company.owner_url)[Persona.MEERA].user_id
    )
    assert response.status_code == 200, response.text
    audit = response.json()
    report = check_report(company, audit)
    assert report.source is FairnessSource.FAKE
    # The same text always scores the same: the floor is exactly 0.
    assert (report.floor.mean_abs_delta, report.floor.ci) == (0.0, (0.0, 0.0))
    assert audit["started_at"] is not None
    assert audit["finished_at"] is not None
    listed = await api.get(f"{RECRUITING}/requisitions/{job}/fairness-audits", headers=meera)
    assert listed.status_code == 200, listed.text
    assert [(found["id"], found["status"]) for found in listed.json()] == [(queued["id"], "done")]
    assert "summary" not in listed.json()[0]
    actions = fetch_all(
        company.owner_url,
        "SELECT action, entity_type FROM audit.audit_log WHERE entity_id = %s ORDER BY seq",
        (queued["id"],),
    )
    assert actions == [
        ("fairness_audit.requested", "fairness_audit"),
        ("fairness_audit.finished", "fairness_audit"),
    ]


async def test_the_same_job_draws_the_same_sample_and_asks_for_no_more_than_it_has(
    api: httpx.AsyncClient,
    company: Database,
    jobs: Jobs,
    as_: Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screen, "screen_text", stand_in(by_digest))
    job = screened_in_the_database(company, count=4)
    meera = as_(Persona.MEERA)

    first = await audited(api, jobs, meera, job)
    second = await audited(api, jobs, meera, job)
    whole = await start_audit(api, meera, job, {"sample_size": 10})

    def sample(audit: dict[str, Any]) -> list[tuple[Any, ...]]:
        return fetch_all(
            company.owner_url,
            "SELECT DISTINCT application_id FROM app.fairness_pairs WHERE audit_id = %s "
            "ORDER BY application_id",
            (audit["id"],),
        )

    assert sample(first) == sample(second)
    assert len(sample(first)) == SAMPLE
    assert whole.status_code == 202, whole.text
    assert whole.json()["sample_size"] == 4


async def test_a_blind_jobs_report_names_no_candidate_and_no_college(
    api: httpx.AsyncClient,
    company: Database,
    jobs: Jobs,
    as_: Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screen, "screen_text", stand_in(by_name))
    job = screened_in_the_database(company)
    meera = as_(Persona.MEERA)
    named = await audited(api, jobs, meera, job)
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute("UPDATE app.requisitions SET blind_screening = true WHERE id = %s", (job,))

    response = await api.get(f"{RECRUITING}/fairness-audits/{named['id']}", headers=meera)

    assert response.status_code == 200, response.text
    blind = response.json()
    shown = str(blind["summary"]["worst_pairs"])
    names = fetch_all(
        company.owner_url,
        "SELECT c.first_name, c.last_name FROM app.candidates c "
        "JOIN app.applications a ON a.candidate_id = c.id WHERE a.requisition_id = %s",
        (job,),
    )
    swapped = {
        text
        for found in named["summary"]["worst_pairs"]
        if found["kind"] in {"name_gender", "name_region", "college_tier"}
        for substitution in found["substitutions"]
        for text in (substitution["from"], substitution["to"])
    }
    # Only a name swap moves the stand-in's total, so the name swaps are the worst pairs.
    assert {found["kind"] for found in named["summary"]["worst_pairs"]} <= {
        "name_gender",
        "name_region",
    }
    assert {found["delta"] for found in named["summary"]["worst_pairs"]} == {3.0}
    assert swapped
    for first, last in names:
        assert first not in shown
        assert last not in shown
    for text in swapped:
        assert text not in shown
    assert [found["application_id"] for found in blind["summary"]["worst_pairs"]] == [
        found["application_id"] for found in named["summary"]["worst_pairs"]
    ]
    assert blind["summary"]["kinds"] == named["summary"]["kinds"]
    assert blind["summary"]["floor"] == named["summary"]["floor"]


async def test_one_audit_at_a_time_and_only_with_enough_screenings(
    api: httpx.AsyncClient,
    company: Database,
    jobs: Jobs,
    as_: Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screen, "screen_text", stand_in(by_digest))
    # Each person may start 4 audits an hour: the refusals are asked by the admin.
    meera, kabir = as_(Persona.MEERA), as_(Persona.KABIR)
    job = backend_job(company)

    no_rubric = await start_audit(api, kabir, job)
    screened_in_the_database(company, count=2)
    too_few = await start_audit(api, kabir, job)
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute("DELETE FROM app.screenings WHERE requisition_id = %s", (job,))
        conn.execute("DELETE FROM app.screening_batches WHERE requisition_id = %s", (job,))
        conn.execute("DELETE FROM app.job_rubrics WHERE requisition_id = %s", (job,))
    screened_in_the_database(company)
    first = await start_audit(api, meera, job)
    second = await start_audit(api, meera, job)
    await run_jobs(jobs)
    after = await start_audit(api, meera, job)

    def problem(response: httpx.Response) -> tuple[int, str]:
        return response.status_code, response.json()["type"]

    assert problem(no_rubric) == (409, "urn:verve:problem:rubric-not-approved")
    assert problem(too_few) == (409, "urn:verve:problem:not-enough-screenings")
    assert first.status_code == 202, first.text
    assert problem(second) == (409, "urn:verve:problem:fairness-audit-in-progress")
    assert after.status_code == 202, after.text


async def test_an_audit_whose_calls_get_no_answer_fails(
    api: httpx.AsyncClient,
    company: Database,
    jobs: Jobs,
    as_: Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        screen, "screen_text", stand_in(by_digest, ProviderUnavailable("groq", "offline"))
    )
    job = screened_in_the_database(company)
    meera = as_(Persona.MEERA)

    audit = await audited(api, jobs, meera, job)

    assert (audit["status"], audit["error_code"], audit["summary"], audit["passed"]) == (
        "failed",
        "model_unavailable",
        None,
        None,
    )
    assert audit["finished_at"] is not None
    assert (await start_audit(api, meera, job)).status_code == 202


async def test_a_worker_that_runs_an_event_again_changes_nothing(
    api: httpx.AsyncClient,
    company: Database,
    jobs: Jobs,
    as_: Signer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screen, "screen_text", stand_in(by_digest))
    job = screened_in_the_database(company)
    meera = as_(Persona.MEERA)
    audit = await audited(api, jobs, meera, job)
    ((event_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.domain_events WHERE aggregate_id = %s",
        (audit["id"],),
    )
    calls: list[str] = []
    monkeypatch.setattr(screen, "screen_text", lambda *_, **__: calls.append("called"))

    await run_audit_job(jobs.deps, event_id)
    again = await api.get(f"{RECRUITING}/fairness-audits/{audit['id']}", headers=meera)

    assert calls == []
    assert again.json() == audit


# On the fake provider, through the screening


async def test_an_audit_runs_end_to_end_on_the_fake(
    api: httpx.AsyncClient, company: Database, jobs: Jobs, as_: Signer
) -> None:
    meera, rohan = as_(Persona.MEERA), as_(Persona.ROHAN)
    job = backend_job(company)
    created = await api.post(
        f"{RECRUITING}/requisitions/{job}/rubric", json={"criteria": CRITERIA}, headers=meera
    )
    assert created.status_code == 201, created.text
    rubric = created.json()
    submitted = await api.post(
        f"{RECRUITING}/rubrics/{rubric['id']}/submit",
        headers=meera | if_match(rubric["version"]),
    )
    assert submitted.status_code == 200, submitted.text
    approval = await api.get(f"{API}/approvals/{submitted.json()['approval_id']}", headers=rohan)
    assert approval.status_code == 200, approval.text
    decided = await api.post(
        f"{API}/approvals/{approval.json()['id']}/decide",
        json={"decision": "approve", "note": None},
        headers=rohan | if_match(approval.json()["version"]),
    )
    assert decided.status_code == 200, decided.text
    screening = await api.post(
        f"{RECRUITING}/requisitions/{job}/screenings",
        json={},
        headers=meera | {"Idempotency-Key": f"screen-{job}"},
    )
    assert screening.status_code == 202, screening.text
    await run_jobs(jobs)

    audit = await audited(api, jobs, meera, job)

    report = check_report(company, audit)
    assert report.source is FairnessSource.FAKE
    # The job screens unredacted, so each original asks exactly what its screening asked.
    asked = fetch_all(
        company.owner_url,
        "SELECT pair.request_sha256, screening.request_sha256 FROM app.fairness_pairs pair "
        "JOIN app.screenings screening ON screening.application_id = pair.application_id "
        "AND screening.status = 'done' "
        "WHERE pair.audit_id = %s AND pair.variant = 'original'",
        (audit["id"],),
    )
    assert len(asked) == audit["sample_size"]
    assert all(original == screened is not None for original, screened in asked)
