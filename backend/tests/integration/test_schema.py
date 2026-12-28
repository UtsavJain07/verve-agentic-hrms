"""The migrated schema: the models mirror it, row-level security guards it, audit rows stay put."""

from typing import Final

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import Column, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from testkit.databases import Database, fetch_all
from verve.ai.analytics.models import AnalyticsQueryRow
from verve.ai.copilot.models import (
    AgentActionRow,
    AgentEventRow,
    AgentFeedbackRow,
    AgentMessageRow,
    AgentRunRow,
    AgentThreadRow,
)
from verve.ai.guardrails.events import GuardrailEventRow
from verve.ai.llm.embedding_cache import EmbeddingCacheRow
from verve.ai.llm.ledger import LlmCallRow
from verve.ai.quality.models import EvalResultRow, EvalRunRow
from verve.ai.rag.models import RagAnswerRow
from verve.core.db import libpq_url, make_engine, violated_constraint
from verve.core.idempotency import IdempotencyRecord
from verve.core.models import Base
from verve.mcp.activity import McpCallRow
from verve.modules.analytics.models import AnalyticsPinRow
from verve.modules.approvals.mcp_actions import McpActionRow
from verve.modules.approvals.models import Approval
from verve.modules.audit.models import AuditLog
from verve.modules.comms.models import Announcement, AnnouncementReaction
from verve.modules.events.models import DomainEvent
from verve.modules.files.models import StoredFileRow
from verve.modules.identity.models import PersonalAccessToken, RefreshToken, User
from verve.modules.knowledge.models import DocumentChunkRow, DocumentRow, DocumentVersionRow
from verve.modules.leave.models import (
    Availability,
    LeaveLock,
    LeaveRequest,
    LeaveType,
    LedgerEntry,
)
from verve.modules.notifications.models import EmailMessage, Notification, NotificationPreference
from verve.modules.onboarding.models import (
    ChecklistRow,
    ChecklistTaskRow,
    ChecklistTemplateRow,
    TemplateTaskRow,
)
from verve.modules.org.grades import GradeRow
from verve.modules.org.models import (
    Compensation,
    Department,
    Employee,
    EmployeePrivate,
    JobHistory,
    Location,
    ReportingClosure,
)
from verve.modules.payroll.models import (
    BankChangeRequest,
    PayrollAnomaly,
    PayrollRun,
    PayrollRunTotals,
    Payslip,
    PayslipLine,
    SalaryStructure,
)
from verve.modules.performance.models import (
    Goal,
    KeyResult,
    NineBoxPlacement,
    Review,
    ReviewCycle,
)
from verve.modules.recruiting.fairness import FairnessAuditRow, FairnessPairRow
from verve.modules.recruiting.models import (
    ApplicationMoveRow,
    ApplicationRow,
    CandidateRow,
    InterviewPanelistRow,
    InterviewRow,
    JobRubricRow,
    OfferRow,
    OfferTemplateRow,
    RequisitionRow,
    ResumeGuardCheckRow,
    ResumeProfileRow,
    ScorecardRatingRow,
    ScorecardRow,
    ScreeningBatchRow,
    ScreeningEvidenceRow,
    ScreeningRow,
    ScreeningScoreRow,
)
from verve.modules.recruiting.resumes import ResumeRow
from verve.modules.time.models import Attendance, Holiday, Regularisation

PROTECTED_SCHEMAS: Final = ["app", "audit", "ai"]
# The policies the analytics views' owner reads through (a LIKE pattern).
ANALYTICS_POLICIES: Final = "%\\_analytics\\_select"
MODELS: Final = (
    User,
    RefreshToken,
    IdempotencyRecord,
    Department,
    Location,
    Employee,
    EmployeePrivate,
    Compensation,
    JobHistory,
    ReportingClosure,
    AuditLog,
    DomainEvent,
    Notification,
    NotificationPreference,
    EmailMessage,
    Holiday,
    Attendance,
    Regularisation,
    LeaveType,
    LedgerEntry,
    LeaveLock,
    LeaveRequest,
    Availability,
    Approval,
    SalaryStructure,
    PayrollRun,
    PayrollRunTotals,
    Payslip,
    PayslipLine,
    PayrollAnomaly,
    BankChangeRequest,
    GradeRow,
    ReviewCycle,
    Goal,
    KeyResult,
    Review,
    NineBoxPlacement,
    Announcement,
    AnnouncementReaction,
    StoredFileRow,
    RequisitionRow,
    CandidateRow,
    ApplicationRow,
    ApplicationMoveRow,
    ResumeRow,
    InterviewRow,
    InterviewPanelistRow,
    ScorecardRow,
    ScorecardRatingRow,
    OfferTemplateRow,
    OfferRow,
    ChecklistTemplateRow,
    TemplateTaskRow,
    ChecklistRow,
    ChecklistTaskRow,
    RagAnswerRow,
    EmbeddingCacheRow,
    LlmCallRow,
    DocumentRow,
    DocumentVersionRow,
    DocumentChunkRow,
    AgentThreadRow,
    AgentRunRow,
    AgentMessageRow,
    AgentEventRow,
    AgentActionRow,
    AgentFeedbackRow,
    ResumeProfileRow,
    ResumeGuardCheckRow,
    JobRubricRow,
    ScreeningBatchRow,
    ScreeningRow,
    ScreeningScoreRow,
    ScreeningEvidenceRow,
    FairnessAuditRow,
    FairnessPairRow,
    AnalyticsQueryRow,
    AnalyticsPinRow,
    GuardrailEventRow,
    EvalRunRow,
    EvalResultRow,
    PersonalAccessToken,
    McpCallRow,
    McpActionRow,
)
# How Postgres's format_type() spells each type the models compile to.
POSTGRES_TYPES: Final = {
    "BIGINT": "bigint",
    "BOOLEAN": "boolean",
    "BYTEA": "bytea",
    "CHAR(2)": "character(2)",
    "CHAR(3)": "character(3)",
    "CHAR(7)": "character(7)",
    "CHAR(64)": "character(64)",
    "CITEXT": "citext",
    "DATE": "date",
    "DOUBLE PRECISION": "double precision",
    "INET": "inet",
    "INT4RANGE": "int4range",
    "INTEGER": "integer",
    "JSONB": "jsonb",
    "NUMERIC(10, 3)": "numeric(10,3)",
    "NUMERIC(12, 2)": "numeric(12,2)",
    "NUMERIC(12, 6)": "numeric(12,6)",
    "NUMERIC(14, 2)": "numeric(14,2)",
    "NUMERIC(3, 2)": "numeric(3,2)",
    "NUMERIC(4, 1)": "numeric(4,1)",
    "NUMERIC(4, 2)": "numeric(4,2)",
    "NUMERIC(4, 3)": "numeric(4,3)",
    "NUMERIC(5, 2)": "numeric(5,2)",
    "NUMERIC(5, 4)": "numeric(5,4)",
    "NUMERIC(8, 1)": "numeric(8,1)",
    "SMALLINT": "smallint",
    "TEXT": "text",
    "TEXT[]": "text[]",
    "TIMESTAMP WITH TIME ZONE": "timestamp with time zone",
    "TSVECTOR": "tsvector",
    "UUID": "uuid",
    "UUID[]": "uuid[]",
    "VARCHAR": "text",
    "VECTOR(384)": "vector(384)",
}
TABLES: Final = (
    "SELECT n.nspname || '.' || c.relname, c.relrowsecurity, c.relforcerowsecurity "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') ORDER BY 1"
)
COLUMNS: Final = (
    "SELECT n.nspname || '.' || c.relname, a.attname, format_type(a.atttypid, a.atttypmod), "
    "NOT a.attnotnull, a.attgenerated <> '' "
    "FROM pg_attribute a "
    "JOIN pg_class c ON c.oid = a.attrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') AND a.attnum > 0 "
    "AND NOT a.attisdropped"
)
APP_AUDIT_COLUMNS: Final = frozenset(
    {"at", "actor_user_id", "channel", "action", "entity_type", "entity_id"}
    | {"before", "after", "request_id", "run_id", "token_id"}
)
CHAIN_COLUMNS: Final = frozenset({"seq", "chain_seq", "prev_hash", "hash"})


def database_columns(database: Database) -> dict[tuple[str, str], tuple[str, bool, bool]]:
    rows = fetch_all(database.admin_url, COLUMNS, (PROTECTED_SCHEMAS,))
    return {
        (table, column): (type_name, nullable, generated)
        for table, column, type_name, nullable, generated in rows
    }


def postgres_type(column: Column[object]) -> str:
    return POSTGRES_TYPES[column.type.compile(dialect=postgresql.dialect())]


def test_every_table_is_mapped_and_every_model_has_a_table(database: Database) -> None:
    tables = {name for name, _, _ in fetch_all(database.admin_url, TABLES, (PROTECTED_SCHEMAS,))}

    assert {model.__table__.fullname for model in MODELS} == tables
    assert set(Base.metadata.tables) == tables


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__tablename__)
def test_the_model_mirrors_its_table(database: Database, model: type[Base]) -> None:
    table = model.__table__
    in_database = {
        column: shape
        for (name, column), shape in database_columns(database).items()
        if name == table.fullname
    }

    assert set(in_database) == {column.name for column in table.columns}
    for column in table.columns:
        type_name, nullable, generated = in_database[column.name]
        assert type_name == postgres_type(column), column.name
        assert generated is (column.computed is not None), column.name
        # Postgres reports a generated column as nullable; its expression never yields NULL.
        if not generated:
            assert nullable is column.nullable, column.name


def test_row_level_security_is_enabled_on_every_table_and_never_forced(
    database: Database,
) -> None:
    tables = fetch_all(database.admin_url, TABLES, (PROTECTED_SCHEMAS,))

    assert tables
    assert [(name, True, False) for name, _, _ in tables] == tables


def test_policies_apply_to_the_app_role_only(database: Database) -> None:
    # The analytics views' owner reads the tables under them through its own policies, one per
    # table (`<table>_analytics_select`); test_analytics_catalogue checks those.
    policies = fetch_all(
        database.admin_url,
        "SELECT schemaname || '.' || tablename, cmd, roles::text[] FROM pg_policies "
        "WHERE schemaname = ANY(%s) AND policyname NOT LIKE %s",
        (PROTECTED_SCHEMAS, ANALYTICS_POLICIES),
    )
    tables = {name for name, _, _ in fetch_all(database.admin_url, TABLES, (PROTECTED_SCHEMAS,))}

    assert policies
    assert {tuple(roles) for _, _, roles in policies} == {("verve_app",)}
    # Every table can at least be read by someone; a command without a policy is denied.
    assert {table for table, command, _ in policies if command == "SELECT"} == tables
    assert not [command for _, command, _ in policies if command == "ALL"]


def test_the_app_role_may_insert_only_the_audit_columns_it_owns(database: Database) -> None:
    columns = {column.name for column in AuditLog.__table__.columns}
    rows = fetch_all(
        database.admin_url,
        "SELECT name, has_column_privilege('verve_app', 'audit.audit_log', name, 'INSERT') "
        "FROM unnest(%s::text[]) AS name",
        (sorted(columns),),
    )

    assert columns == APP_AUDIT_COLUMNS | CHAIN_COLUMNS
    assert {name for name, allowed in rows if allowed} == APP_AUDIT_COLUMNS


@pytest.mark.parametrize("privilege", ["UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"])
def test_the_app_role_can_never_change_audit_rows(database: Database, privilege: str) -> None:
    (row,) = fetch_all(
        database.admin_url,
        "SELECT has_table_privilege('verve_app', 'audit.audit_log', %s), "
        "has_table_privilege('verve_app', 'audit.audit_log', 'SELECT')",
        (privilege,),
    )

    assert row == (False, True)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit.audit_log SET action = action",
        "DELETE FROM audit.audit_log",
        "TRUNCATE audit.audit_log",
        "INSERT INTO audit.audit_log (seq, at, channel, action, entity_type) "
        "OVERRIDING SYSTEM VALUE VALUES (1, now(), 'system', 'probe.checked', 'probe')",
    ],
    ids=["update", "delete", "truncate", "insert-seq"],
)
def test_even_the_system_context_cannot_rewrite_the_audit_log(
    database: Database, statement: str
) -> None:
    with psycopg.connect(libpq_url(database.app_url)) as conn:
        conn.execute("SELECT set_config('app.role', 'system', false)")
        with pytest.raises(InsufficientPrivilege):
            conn.execute(statement)


@pytest.mark.parametrize("table", ["app.leave_ledger", "app.email_outbox"])
def test_ledgers_are_insert_only_for_the_app_role(database: Database, table: str) -> None:
    (row,) = fetch_all(
        database.admin_url,
        "SELECT has_table_privilege('verve_app', %s, 'INSERT'), "
        "has_table_privilege('verve_app', %s, 'UPDATE'), "
        "has_table_privilege('verve_app', %s, 'DELETE')",
        (table, table, table),
    )

    assert row == (True, False, False)


@pytest.mark.parametrize(
    "table", ["app.application_moves", "app.scorecards", "app.scorecard_ratings"]
)
def test_a_candidates_moves_and_scorecards_are_insert_only_for_the_app_role(
    database: Database, table: str
) -> None:
    # A candidate's history is never rewritten, and a submitted scorecard is final.
    (row,) = fetch_all(
        database.admin_url,
        "SELECT has_table_privilege('verve_app', %s, 'INSERT'), "
        "has_table_privilege('verve_app', %s, 'UPDATE'), "
        "has_table_privilege('verve_app', %s, 'DELETE')",
        (table, table, table),
    )

    assert row == (True, False, False)


def test_the_app_role_may_only_mark_notifications_read(database: Database) -> None:
    rows = fetch_all(
        database.admin_url,
        "SELECT attname, has_column_privilege('verve_app', 'app.notifications', attname, 'UPDATE') "
        "FROM pg_attribute WHERE attrelid = 'app.notifications'::regclass AND attnum > 0 "
        "AND NOT attisdropped",
    )

    assert {name for name, allowed in rows if allowed} == {"read_at"}


def test_pay_history_is_insert_only_for_the_app_role(database: Database) -> None:
    (row,) = fetch_all(
        database.admin_url,
        "SELECT has_table_privilege('verve_app', 'app.compensations', 'INSERT'), "
        "has_table_privilege('verve_app', 'app.compensations', 'UPDATE'), "
        "has_table_privilege('verve_app', 'app.compensations', 'DELETE')",
    )

    assert row == (True, False, False)


def test_only_the_chain_trigger_runs_as_the_owner(database: Database) -> None:
    definers = fetch_all(
        database.admin_url,
        "SELECT n.nspname || '.' || p.proname FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE p.prosecdef AND n.nspname = ANY(%s)",
        (PROTECTED_SCHEMAS,),
    )

    assert definers == [("audit.chain_row",)]


def test_a_proposed_action_changes_only_its_decision_columns(database: Database) -> None:
    # The proposal itself (tool, arguments as proposed, risk, run) is never rewritten.
    rows = fetch_all(
        database.admin_url,
        "SELECT attname, has_column_privilege('verve_app', 'ai.agent_actions', attname, 'UPDATE') "
        "FROM pg_attribute WHERE attrelid = 'ai.agent_actions'::regclass AND attnum > 0 "
        "AND NOT attisdropped",
    )

    assert {name for name, allowed in rows if allowed} == {
        "status",
        "edited_args",
        "preview",
        "preview_sha256",
        "decided_via",
        "decided_by",
        "decided_at",
        "decision_note",
        "approval_id",
        "result",
        "error_code",
        "executed_at",
        "updated_at",
        "version",
    }


@pytest.mark.parametrize("table", ["ai.agent_messages", "ai.agent_events"])
def test_a_conversations_messages_and_a_runs_events_are_never_rewritten(
    database: Database, table: str
) -> None:
    (row,) = fetch_all(
        database.admin_url,
        "SELECT has_table_privilege('verve_app', %s, 'INSERT'), "
        "has_table_privilege('verve_app', %s, 'UPDATE')",
        (table, table),
    )

    assert row == (True, False)


def test_the_graph_checkpoints_are_the_savers_four_tables_and_nothing_more(
    database: Database,
) -> None:
    # The saver's tables have no row-level security by design: only the checkpoint store opens
    # them, after the caller's right to the run was checked. So they stay out of
    # PROTECTED_SCHEMAS, and this test pins what the schema holds and what the app role may do.
    tables = fetch_all(
        database.admin_url,
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'langgraph' AND c.relkind IN ('r', 'p') ORDER BY 1",
    )
    privileges = fetch_all(
        database.admin_url,
        "SELECT c.relname, p.privilege FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', "
        "'REFERENCES', 'TRIGGER']) AS p(privilege) "
        "WHERE n.nspname = 'langgraph' AND c.relkind IN ('r', 'p') "
        "AND has_table_privilege('verve_app', c.oid, p.privilege)",
    )

    assert [name for (name,) in tables] == [
        "checkpoint_blobs",
        "checkpoint_migrations",
        "checkpoint_writes",
        "checkpoints",
    ]
    assert {privilege for _, privilege in privileges} <= {"SELECT", "INSERT", "UPDATE", "DELETE"}


async def test_the_name_of_a_violated_constraint_reaches_the_application(
    database: Database,
) -> None:
    engine = make_engine(database.owner_url)
    department = (
        "INSERT INTO app.departments (name, code, hue, created_at, updated_at, version) "
        "VALUES ('Probe', 'PRB', 0, now(), now(), 1)"
    )
    try:
        async with engine.connect() as conn:
            await conn.execute(text(department))
            with pytest.raises(IntegrityError) as raised:
                await conn.execute(text(department))
            await conn.rollback()
    finally:
        await engine.dispose()

    assert violated_constraint(raised.value) == "uq_departments_code"
