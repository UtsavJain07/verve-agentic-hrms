"""The migrations: schemas, owners, the app role's privileges, and going down and up."""

import re
import uuid
from typing import Any, Final, LiteralString

import psycopg
import pytest
from alembic import command
from psycopg import sql
from psycopg.errors import InsufficientPrivilege
from typer.testing import CliRunner

from testkit.cli import plain
from testkit.databases import Database, fetch_all
from verve import cli
from verve.core.db import libpq_url
from verve.modules.approvals.models import SubjectType
from verve.modules.events.models import Topic
from verve.modules.events.service import NOTIFIED_TOPICS
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.org.models import JobChange
from verve.ops.migrations import alembic_config, run_migrations

SCHEMAS: Final = ("ai", "analytics", "app", "audit", "langgraph", "procrastinate")
APP_SCHEMAS: Final = ("ai", "app", "audit", "langgraph", "procrastinate")
SCHEMA_OWNERS: Final = (
    "SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace "
    "WHERE nspname = ANY(%s) ORDER BY nspname"
)
REVISION: Final = "SELECT version_num FROM public.alembic_version"
HEAD: Final = [("0040",)]
# The lists that tables of several revisions share: (constraint, or the column with a default).
SHARED_LISTS: Final = (
    "ck_domain_events_topic",
    "ck_notifications_kind",
    "ck_email_outbox_kind",
    "ck_notification_preferences_email_kinds",
    "ck_approvals_subject_type",
    "ck_job_history_reason",
)
CHECKS: Final = (
    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = ANY(%s)"
)
PREFERENCES_DEFAULT: Final = (
    "SELECT column_default FROM information_schema.columns WHERE table_schema = 'app' "
    "AND table_name = 'notification_preferences' AND column_name = 'email_kinds'"
)
EARLIER_TOPICS: Final = (
    "leave.requested",
    "leave.decided",
    "leave.cancelled",
    "leave.withdrawn",
    "regularisation.requested",
    "regularisation.decided",
    "approval.reminder",
    "employee.exited",
)
PAYROLL_TOPICS: Final = (
    "payroll.compute_requested",
    "payroll.computed",
    "payroll.review_requested",
    "payroll.decided",
    "payslip.released",
    "bank_change.requested",
    "bank_change.decided",
)
TALENT_TOPICS: Final = ("review.self_submitted", "review.completed", "announcement.published")
RECRUITING_TOPICS: Final = (
    "requisition.requested",
    "requisition.decided",
    "application.received",
    "interview.scheduled",
    "interview.cancelled",
    "scorecard.submitted",
)
ONBOARDING_TOPICS: Final = ("application.hired", "checklist.created", "checklist.task_overdue")
KNOWLEDGE_TOPICS: Final = ("document.uploaded", "document.ingested")
RECRUITING_AI_TOPICS: Final = ("screening.requested", "fairness_audit.requested")
# The topics there were once the onboarding revision was in.
ONBOARDED_TOPICS: Final = (
    EARLIER_TOPICS
    + PAYROLL_TOPICS
    + TALENT_TOPICS
    + RECRUITING_TOPICS
    + ("resume.uploaded", "offer.sent", "offer.decided")
    + ONBOARDING_TOPICS
)
# Topics that only start a job: no one is notified of them, so they are never a kind.
INTERNAL_TOPICS: Final = (
    "payroll.compute_requested",
    "resume.uploaded",
    "document.uploaded",
    "screening.requested",
    "fairness_audit.requested",
)
TOPICS_AT: Final = {
    "0009": EARLIER_TOPICS,
    "0010": EARLIER_TOPICS,
    "0011": EARLIER_TOPICS + PAYROLL_TOPICS,
    "0012": EARLIER_TOPICS + PAYROLL_TOPICS + TALENT_TOPICS[:2],
    "0013": EARLIER_TOPICS + PAYROLL_TOPICS + TALENT_TOPICS,
    "0014": EARLIER_TOPICS + PAYROLL_TOPICS + TALENT_TOPICS,
    "0015": EARLIER_TOPICS + PAYROLL_TOPICS + TALENT_TOPICS + RECRUITING_TOPICS,
    "0016": EARLIER_TOPICS
    + PAYROLL_TOPICS
    + TALENT_TOPICS
    + RECRUITING_TOPICS
    + ("resume.uploaded",),
    "0017": EARLIER_TOPICS
    + PAYROLL_TOPICS
    + TALENT_TOPICS
    + RECRUITING_TOPICS
    + ("resume.uploaded", "offer.sent", "offer.decided"),
    "0018": ONBOARDED_TOPICS,
    # The usage log and the embedding cache share no list.
    "0019": ONBOARDED_TOPICS,
    "0020": ONBOARDED_TOPICS,
    "0021": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS,
    "0022": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS,
    # The assistant's tables add no topic.
    "0023": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS,
    "0024": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS,
    "0025": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS,
    "0026": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS,
    "0027": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    # The screening, fairness and analytics tables add no topic.
    "0028": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0029": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0030": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0031": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0032": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0033": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0034": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0035": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    # Access tokens, MCP activity and actions, and guardrail events add no topic.
    "0036": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0037": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0038": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    "0039": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
    # The evaluation results add no topic.
    "0040": ONBOARDED_TOPICS + KNOWLEDGE_TOPICS + RECRUITING_AI_TOPICS,
}
REVISIONS: Final = tuple(TOPICS_AT)
# A probe row of each kind: one the first of these revisions knows, then one of each later one.
PROBE_TOPICS: Final = (
    "leave.requested",
    "payroll.computed",
    "review.completed",
    "announcement.published",
    "requisition.requested",
    "resume.uploaded",
    "offer.sent",
    "application.hired",
    "document.uploaded",
    "screening.requested",
)
PROBE_KINDS: Final = (
    "leave.decided",
    "payslip.released",
    "review.completed",
    "announcement.published",
    "requisition.decided",
    "offer.decided",
    "checklist.created",
    "document.ingested",
)
# An approval of each subject added after the first revision, and the revision that added it.
PROBE_APPROVALS: Final = {
    "payroll_run": uuid.uuid4(),
    "bank_change": uuid.uuid4(),
    "requisition": uuid.uuid4(),
    "agent_action": uuid.uuid4(),
    "rubric": uuid.uuid4(),
    "mcp_action": uuid.uuid4(),
}
SUBJECT_ADDED_IN: Final = {
    "payroll_run": "0011",
    "bank_change": "0011",
    "requisition": "0015",
    "agent_action": "0024",
    "rubric": "0029",
    "mcp_action": "0038",
}
PROBE_JOB_CHANGE: Final = uuid.uuid4()
# Priya turned two kinds off; Arjun chose only the kinds there were before payroll.
PRIYA_OFF: Final = ("leave.decided", "payslip.released")


def schema_owners(url: str) -> list[tuple[object, ...]]:
    return fetch_all(url, SCHEMA_OWNERS, (list(SCHEMAS),))


def run(url: str, query: LiteralString, params: tuple[Any, ...] = ()) -> None:
    with psycopg.connect(libpq_url(url)) as conn:
        conn.execute(query, params)


def quoted_values(definition: str) -> tuple[str, ...]:
    return tuple(re.findall(r"'([^']*)'", definition))


def shared_lists(url: str) -> dict[str, tuple[str, ...]]:
    lists = {
        name: quoted_values(definition)
        for name, definition in fetch_all(url, CHECKS, (list(SHARED_LISTS),))
    }
    ((default,),) = fetch_all(url, PREFERENCES_DEFAULT)
    return lists | {"email_kinds default": quoted_values(default)}


def kinds(topics: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(topic for topic in topics if topic not in INTERNAL_TOPICS)


def subjects_at(revision: str) -> tuple[str, ...]:
    """The approval subjects added after the first revision that `revision` knows."""
    return tuple(subject for subject, added in SUBJECT_ADDED_IN.items() if revision >= added)


def expected_lists(revision: str) -> dict[str, tuple[str, ...]]:
    topics = TOPICS_AT[revision]
    subjects = ("leave_request", "regularisation")
    reasons = ("join", "transfer", "promotion")
    return {
        "ck_domain_events_topic": topics,
        "ck_notifications_kind": kinds(topics),
        "ck_email_outbox_kind": kinds(topics),
        "ck_notification_preferences_email_kinds": kinds(topics),
        "email_kinds default": kinds(topics),
        "ck_approvals_subject_type": subjects + subjects_at(revision),
        "ck_job_history_reason": reasons
        + (("demotion",) if revision >= "0012" else ())
        + ("exit",),
    }


def preferences(url: str) -> dict[str, tuple[str, ...]]:
    rows = fetch_all(
        url,
        "SELECT u.email, p.email_kinds FROM app.notification_preferences p "
        "JOIN app.users u ON u.id = p.user_id",
    )
    return {email: tuple(chosen) for email, chosen in rows}


def add_probes(url: str) -> None:
    """Rows of the kinds each revision adds, made at the latest revision."""
    priya = PERSONA_EMAILS[Persona.PRIYA]
    for topic in PROBE_TOPICS:
        run(
            url,
            "INSERT INTO app.domain_events (topic, aggregate_type, aggregate_id, payload, "
            "occurred_at) VALUES (%s, 'probe', %s, '{}', now())",
            (topic, uuid.uuid4()),
        )
    for kind in PROBE_KINDS:
        run(
            url,
            "INSERT INTO app.notifications (user_id, kind, title, body, created_at) "
            "SELECT id, %s, 'Probe', 'Probe', now() FROM app.users WHERE email = %s",
            (kind, priya),
        )
        run(
            url,
            "INSERT INTO app.email_outbox (to_address, subject, body_text, kind, created_at) "
            "VALUES (%s, 'Probe', 'Probe', %s, now())",
            (priya, kind),
        )
    for subject, approval_id in PROBE_APPROVALS.items():
        if subject in ("agent_action", "mcp_action"):
            # A proposal, from the assistant or an editor, is of its own kind and waits for its
            # asker alone.
            run(
                url,
                "INSERT INTO app.approvals (id, subject_type, subject_id, kind, requested_by, "
                "approver_rule, approver_id, status, due_at, created_at, updated_at, version) "
                "SELECT %s, %s, uuidv7(), 'agent_action', requested_by, 'requester', "
                "requested_by, 'pending', due_at, created_at, updated_at, 1 "
                "FROM app.approvals LIMIT 1",
                (approval_id, subject),
            )
            continue
        run(
            url,
            "INSERT INTO app.approvals (id, subject_type, subject_id, kind, requested_by, "
            "approver_rule, approver_id, status, due_at, created_at, updated_at, version) "
            "SELECT %s, %s, uuidv7(), kind, requested_by, approver_rule, approver_id, "
            "'pending', due_at, created_at, updated_at, 1 FROM app.approvals LIMIT 1",
            (approval_id, subject),
        )
    run(
        url,
        "INSERT INTO app.job_history (id, employee_id, effective_from, department_id, title, "
        "grade, manager_id, location_id, reason, created_at, updated_at, version) "
        "SELECT %s, employee_id, effective_from, department_id, title, grade, manager_id, "
        "location_id, 'demotion', created_at, updated_at, 1 FROM app.job_history LIMIT 1",
        (PROBE_JOB_CHANGE,),
    )
    head_kinds = kinds(TOPICS_AT[REVISIONS[-1]])
    for email, chosen in (
        (priya, [kind for kind in head_kinds if kind not in PRIYA_OFF]),
        (PERSONA_EMAILS[Persona.ARJUN], list(EARLIER_TOPICS)),
    ):
        run(
            url,
            "INSERT INTO app.notification_preferences (user_id, email_kinds, created_at, "
            "updated_at, version) SELECT id, %s, now(), now(), 1 FROM app.users WHERE email = %s",
            (chosen, email),
        )


def probes(url: str) -> dict[str, list[str]]:
    """What is left of the probe rows."""

    def listed(query: LiteralString, params: tuple[Any, ...] = ()) -> list[str]:
        return sorted(value for (value,) in fetch_all(url, query, params))

    return {
        "events": listed("SELECT topic FROM app.domain_events WHERE aggregate_type = 'probe'"),
        "notifications": listed("SELECT kind FROM app.notifications WHERE title = 'Probe'"),
        "emails": listed("SELECT kind FROM app.email_outbox WHERE subject = 'Probe'"),
        "approvals": listed(
            "SELECT subject_type FROM app.approvals WHERE id = ANY(%s)",
            (list(PROBE_APPROVALS.values()),),
        ),
        "job change": listed(
            "SELECT reason FROM app.job_history WHERE id = %s", (PROBE_JOB_CHANGE,)
        ),
    }


def expected_probes(revision: str) -> dict[str, list[str]]:
    """The probe rows a downgrade to `revision` keeps: those of the kinds it knows."""
    topics = TOPICS_AT[revision]
    return {
        "events": sorted(topic for topic in PROBE_TOPICS if topic in topics),
        "notifications": sorted(kind for kind in PROBE_KINDS if kind in topics),
        "emails": sorted(kind for kind in PROBE_KINDS if kind in topics),
        "approvals": sorted(subjects_at(revision)),
        "job change": ["demotion" if revision >= "0012" else "transfer"],
    }


def test_the_database_is_at_the_latest_revision(database: Database) -> None:
    assert fetch_all(database.app_url, REVISION) == HEAD


def test_schemas_belong_to_the_owner_roles(database: Database) -> None:
    owners = dict(schema_owners(database.admin_url))

    assert owners == dict.fromkeys(APP_SCHEMAS, "verve_owner") | {"analytics": "analytics_owner"}


def test_the_app_role_uses_its_schemas_and_never_analytics(database: Database) -> None:
    usage = fetch_all(
        database.admin_url,
        "SELECT nspname, has_schema_privilege('verve_app', nspname, 'USAGE'), "
        "has_schema_privilege('verve_app', nspname, 'CREATE'), "
        "has_schema_privilege('verve_analytics', nspname, 'USAGE') "
        "FROM pg_namespace WHERE nspname = ANY(%s) ORDER BY nspname",
        (list(SCHEMAS),),
    )

    expected = [(schema, True, False, False) for schema in SCHEMAS]
    expected[SCHEMAS.index("analytics")] = ("analytics", False, False, True)
    assert usage == expected


def test_new_tables_get_the_app_roles_privileges(database: Database) -> None:
    with psycopg.connect(libpq_url(database.owner_url)) as conn:
        for schema in ("app", "audit"):
            conn.execute(
                sql.SQL("CREATE TABLE {}.privilege_probe (id bigint)").format(
                    sql.Identifier(schema)
                )
            )
        conn.execute("CREATE SEQUENCE app.privilege_probe_seq")
        privileges = conn.execute(
            "SELECT "
            "has_table_privilege('verve_app', 'app.privilege_probe', "
            "'SELECT, INSERT, UPDATE, DELETE'), "
            "has_table_privilege('verve_app', 'audit.privilege_probe', 'SELECT, INSERT'), "
            "has_table_privilege('verve_app', 'audit.privilege_probe', 'UPDATE'), "
            "has_table_privilege('verve_app', 'audit.privilege_probe', 'DELETE'), "
            "has_sequence_privilege('verve_app', 'app.privilege_probe_seq', 'USAGE, SELECT')"
        ).fetchone()
        conn.rollback()

    assert privileges == (True, True, False, False, True)


def test_the_app_role_cannot_create_tables(database: Database) -> None:
    with (
        psycopg.connect(libpq_url(database.app_url)) as conn,
        pytest.raises(InsufficientPrivilege),
    ):
        conn.execute("CREATE TABLE app.not_allowed (id bigint)")


def test_the_shared_lists_match_the_code_at_the_latest_revision(database: Database) -> None:
    notified = tuple(NOTIFIED_TOPICS)

    assert shared_lists(database.owner_url) == {
        "ck_domain_events_topic": tuple(Topic),
        "ck_notifications_kind": notified,
        "ck_email_outbox_kind": notified,
        "ck_notification_preferences_email_kinds": notified,
        "email_kinds default": notified,
        "ck_approvals_subject_type": tuple(SubjectType),
        "ck_job_history_reason": tuple(JobChange),
    }
    assert expected_lists(REVISIONS[-1]) == shared_lists(database.owner_url)


def test_each_revision_widens_the_shared_lists_and_its_downgrade_narrows_them(
    company: Database,
) -> None:
    url, config = company.owner_url, alembic_config(company.owner_url)
    priya, arjun = PERSONA_EMAILS[Persona.PRIYA], PERSONA_EMAILS[Persona.ARJUN]
    add_probes(url)

    for revision in reversed(REVISIONS[:-1]):
        command.downgrade(config, revision)
        known = kinds(TOPICS_AT[revision])
        assert shared_lists(url) == expected_lists(revision), revision
        assert probes(url) == expected_probes(revision), revision
        assert preferences(url) == {
            priya: tuple(kind for kind in known if kind not in PRIYA_OFF),
            arjun: EARLIER_TOPICS,
        }, revision
    for revision in REVISIONS[1:]:
        command.upgrade(config, revision)
        known = kinds(TOPICS_AT[revision])
        assert shared_lists(url) == expected_lists(revision), revision
        assert probes(url) == expected_probes("0009"), revision
        # Kinds a revision adds reach everyone who chose their kinds, as they would a new user.
        assert preferences(url) == {
            priya: tuple(kind for kind in known if kind != "leave.decided"),
            arjun: known,
        }, revision


def test_migrations_go_down_and_up_again(fresh_database: Database) -> None:
    url = fresh_database.owner_url

    run_migrations(url)
    assert fetch_all(url, REVISION) == HEAD
    command.downgrade(alembic_config(url), "base")
    assert schema_owners(url) == []
    assert fetch_all(url, REVISION) == []
    run_migrations(url)

    assert fetch_all(url, REVISION) == HEAD
    assert len(schema_owners(url)) == len(SCHEMAS)


def test_alembic_reads_the_owner_url_from_the_environment(
    fresh_database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL_DIRECT", fresh_database.owner_url)

    command.upgrade(alembic_config(), "head")

    assert fetch_all(fresh_database.owner_url, REVISION) == HEAD


def test_cli_migrate(fresh_database: Database) -> None:
    result = CliRunner().invoke(
        cli.app, ["migrate"], env={"DATABASE_URL_DIRECT": fresh_database.owner_url}
    )

    assert result.exit_code == 0, result.output
    assert "The database is at the latest migration, 0040." in plain(result.stdout)
    assert fetch_all(fresh_database.app_url, REVISION) == HEAD
