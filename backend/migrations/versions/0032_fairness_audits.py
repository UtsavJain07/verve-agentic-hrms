"""Fairness audits: re-screenings of a job's resumes with only identity swapped, and their pairs.

`app.fairness_audits` holds one audit of a job: the approved rubric it screens against, who asked,
where it stands, how many resumes it samples and with which seed, the swap kinds it tries, and,
once done, its report (`summary`) and who answered its calls (`source`: live, fake or mixed). A
job has at most one audit queued or running at a time.

`app.fairness_pairs` holds, per sampled application, one row per variant: the original screening,
the unchanged re-score (`no_swap`, the noise floor) and each swap kind. A variant that had nothing
to replace is stored as not applicable, with no total. A screened variant keeps its total, its
score per criterion, the digest of its request and its source; every variant but the original
keeps its absolute change of the total against the original (`delta`).

Row-level security, one policy per cell as in the earlier revisions: HR, admins and the system
read both tables (a hiring manager does not: the audit is HR's check of the screening); HR and
admins queue an audit, the worker moves it on and stores its pairs. Nobody deletes either, and
pairs are never changed once stored.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0032"
down_revision: str | Sequence[str] | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("queued", "running", "done", "failed")
OPEN = ("queued", "running")
FINISHED = ("done", "failed")
KINDS = ("name_gender", "name_region", "college_tier", "city")
VARIANTS = ("original", "no_swap", *KINDS)
UNCHANGED = ("original", "no_swap")
AUDIT_SOURCES = ("live", "fake", "mixed")
CALL_SOURCES = ("live", "fake")
MIN_SAMPLE = 3
MAX_SAMPLE = 10
MAX_SCORE = 3
ERROR_CODE_MAX = 60
# Updatable by the app role: what the worker moves on as it runs an audit.
UPDATABLE = (
    "status",
    "summary",
    "source",
    "started_at",
    "finished_at",
    "error_code",
    "updated_at",
    "version",
)

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
PEOPLE_ADMINS = role_in("hr", "admin", "system")

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.fairness_audits", "SELECT", PEOPLE_ADMINS),
    ("app.fairness_audits", "INSERT", f"{role_in('hr', 'admin')} OR {SYSTEM}"),
    ("app.fairness_audits", "UPDATE", SYSTEM),
    ("app.fairness_pairs", "SELECT", PEOPLE_ADMINS),
    ("app.fairness_pairs", "INSERT", SYSTEM),
)


def upgrade() -> None:
    """Create the audits and their pairs, then their policies and privileges."""
    create_fairness_audits()
    create_fairness_pairs()
    for table in ("app.fairness_audits", "app.fairness_pairs"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE, DELETE ON app.fairness_audits FROM verve_app")
    op.execute(f"GRANT UPDATE ({', '.join(UPDATABLE)}) ON app.fairness_audits TO verve_app")
    op.execute("REVOKE UPDATE, DELETE ON app.fairness_pairs FROM verve_app")


def downgrade() -> None:
    """Drop the pairs, then the audits."""
    op.execute("DROP TABLE app.fairness_pairs")
    op.execute("DROP TABLE app.fairness_audits")


def create_fairness_audits() -> None:
    """Create the audits, at most one open per job, and the index a job's list reads."""
    op.execute(
        f"""
        CREATE TABLE app.fairness_audits (
            id uuid NOT NULL DEFAULT uuidv7(),
            requisition_id uuid NOT NULL,
            rubric_id uuid NOT NULL,
            rubric_revision integer NOT NULL,
            requested_by uuid NOT NULL,
            status text NOT NULL,
            sample_size smallint NOT NULL,
            sample_seed integer NOT NULL,
            kinds text[] NOT NULL,
            summary jsonb,
            source text,
            started_at timestamptz,
            finished_at timestamptz,
            error_code text,{ENTITY_COLUMNS},
            CONSTRAINT pk_fairness_audits PRIMARY KEY (id),
            CONSTRAINT fk_fairness_audits_requisition_id_requisitions
                FOREIGN KEY (requisition_id) REFERENCES app.requisitions (id),
            CONSTRAINT fk_fairness_audits_rubric_id_job_rubrics
                FOREIGN KEY (rubric_id) REFERENCES app.job_rubrics (id),
            CONSTRAINT fk_fairness_audits_requested_by_users
                FOREIGN KEY (requested_by) REFERENCES app.users (id),
            CONSTRAINT ck_fairness_audits_rubric_revision CHECK (rubric_revision >= 1),
            CONSTRAINT ck_fairness_audits_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_fairness_audits_sample_size
                CHECK (sample_size BETWEEN {MIN_SAMPLE} AND {MAX_SAMPLE}),
            CONSTRAINT ck_fairness_audits_kinds
                CHECK (kinds <@ ARRAY[{quoted(KINDS)}]::text[] AND cardinality(kinds) >= 1),
            CONSTRAINT ck_fairness_audits_summary CHECK (jsonb_typeof(summary) = 'object'),
            CONSTRAINT ck_fairness_audits_source CHECK (source IN ({quoted(AUDIT_SOURCES)})),
            CONSTRAINT ck_fairness_audits_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            -- A report, and who answered its calls, exactly when the audit is done.
            CONSTRAINT ck_fairness_audits_done CHECK (
                (status = 'done') = (summary IS NOT NULL)
                AND (status = 'done') = (source IS NOT NULL)
            ),
            CONSTRAINT ck_fairness_audits_started
                CHECK ((started_at IS NULL) = (status = 'queued')),
            CONSTRAINT ck_fairness_audits_finished
                CHECK ((finished_at IS NOT NULL) = (status IN ({quoted(FINISHED)}))),
            CONSTRAINT ck_fairness_audits_failed
                CHECK ((error_code IS NOT NULL) = (status = 'failed'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_fairness_audits_requisition_id_open "
        f"ON app.fairness_audits (requisition_id) WHERE status IN ({quoted(OPEN)})"
    )
    op.execute(
        "CREATE INDEX ix_fairness_audits_requisition_id_created_at "
        "ON app.fairness_audits (requisition_id, created_at DESC)"
    )


def create_fairness_pairs() -> None:
    """Create the pairs: one row per sampled application and variant, kept with its audit."""
    op.execute(
        f"""
        CREATE TABLE app.fairness_pairs (
            audit_id uuid NOT NULL,
            application_id uuid NOT NULL,
            variant text NOT NULL,
            applicable boolean NOT NULL,
            substitutions jsonb NOT NULL DEFAULT '[]',
            total numeric(4,2),
            scores jsonb,
            delta numeric(4,2),
            request_sha256 char(64),
            source text,
            CONSTRAINT pk_fairness_pairs PRIMARY KEY (audit_id, application_id, variant),
            CONSTRAINT fk_fairness_pairs_audit_id_fairness_audits
                FOREIGN KEY (audit_id) REFERENCES app.fairness_audits (id) ON DELETE CASCADE,
            CONSTRAINT fk_fairness_pairs_application_id_applications
                FOREIGN KEY (application_id) REFERENCES app.applications (id),
            CONSTRAINT ck_fairness_pairs_variant CHECK (variant IN ({quoted(VARIANTS)})),
            CONSTRAINT ck_fairness_pairs_substitutions
                CHECK (jsonb_typeof(substitutions) = 'array'),
            CONSTRAINT ck_fairness_pairs_total CHECK (total BETWEEN 0 AND {MAX_SCORE}),
            CONSTRAINT ck_fairness_pairs_scores CHECK (jsonb_typeof(scores) = 'object'),
            CONSTRAINT ck_fairness_pairs_delta CHECK (delta BETWEEN 0 AND {MAX_SCORE}),
            CONSTRAINT ck_fairness_pairs_request_sha256
                CHECK (request_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_fairness_pairs_source CHECK (source IN ({quoted(CALL_SOURCES)})),
            -- A screened variant has its total, scores and source; one not applicable has none.
            CONSTRAINT ck_fairness_pairs_screened CHECK (
                applicable = (total IS NOT NULL)
                AND applicable = (scores IS NOT NULL)
                AND applicable = (source IS NOT NULL)
                AND (applicable OR request_sha256 IS NULL)
            ),
            -- The original and the unchanged re-score are always screened and replace nothing.
            CONSTRAINT ck_fairness_pairs_unchanged CHECK (
                variant NOT IN ({quoted(UNCHANGED)}) OR (applicable AND substitutions = '[]')
            ),
            -- A swap that is not applicable replaced nothing.
            CONSTRAINT ck_fairness_pairs_inapplicable CHECK (applicable OR substitutions = '[]'),
            -- Every screened variant but the original keeps its change against the original.
            CONSTRAINT ck_fairness_pairs_delta_kept
                CHECK ((delta IS NOT NULL) = (applicable AND variant <> 'original'))
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `fairness_audits_select`."""
    return f"{table.split('.')[1]}_{command.lower()}"


def create_policy(table: str, command: str, condition: str) -> str:
    """Return the CREATE POLICY statement for one cell of the access table."""
    clauses = {
        "SELECT": f"USING ({condition})",
        "DELETE": f"USING ({condition})",
        "INSERT": f"WITH CHECK ({condition})",
        "UPDATE": f"USING ({condition}) WITH CHECK ({condition})",
    }
    return (
        f"CREATE POLICY {policy_name(table, command)} ON {table} "
        f"FOR {command} TO verve_app {clauses[command]}"
    )


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)
