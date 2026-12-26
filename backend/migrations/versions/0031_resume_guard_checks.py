"""Resume guard checks: what the check for instructions aimed at an AI found in each resume.

Before a resume is screened, heuristics read its whole text for sentences aimed at an AI (an
override, a scoring command, a fake tag, hidden or encoded text), and the guard model scores it in
overlapping windows. One row per resume upload records the outcome: whether the resume is flagged,
the highest window score with how many windows there were and how many were scored, the reasons,
the quarantined spans (character offsets into the resume's text, which never count as evidence),
whether the guard model or only the heuristics judged it, and the threshold used.

Row-level security, one policy per cell as in the earlier revisions: whoever may read the resume
reads its check (the subquery sees only the resumes the caller's own policies let through); only
the system writes checks; none is ever deleted.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0031"
down_revision: str | Sequence[str] | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCES = ("model", "heuristics")
MODEL_MAX = 100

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
# The subquery sees only the resumes the caller's own policies there let through.
VISIBLE_RESUME = "EXISTS (SELECT 1 FROM app.resumes r WHERE r.id = resume_guard_checks.resume_id)"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. There is
# no DELETE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.resume_guard_checks", "SELECT", VISIBLE_RESUME),
    ("app.resume_guard_checks", "INSERT", SYSTEM),
    ("app.resume_guard_checks", "UPDATE", SYSTEM),
)


def upgrade() -> None:
    """Create the guard checks, their policies and privileges."""
    create_guard_checks()
    op.execute("ALTER TABLE app.resume_guard_checks ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE DELETE ON app.resume_guard_checks FROM verve_app")


def downgrade() -> None:
    """Drop the guard checks."""
    op.execute("DROP TABLE app.resume_guard_checks")


def create_guard_checks() -> None:
    """Create the guard checks and the index that finds an application's checks."""
    op.execute(
        f"""
        CREATE TABLE app.resume_guard_checks (
            id uuid NOT NULL DEFAULT uuidv7(),
            resume_id uuid NOT NULL,
            resume_version integer NOT NULL,
            application_id uuid NOT NULL,
            flagged boolean NOT NULL,
            max_score numeric(5,4),
            windows smallint NOT NULL,
            windows_scored smallint NOT NULL,
            reasons text[] NOT NULL DEFAULT '{{}}',
            quarantined jsonb NOT NULL DEFAULT '[]',
            source text NOT NULL,
            guard_model text,
            threshold numeric(3,2) NOT NULL,
            checked_at timestamptz NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_resume_guard_checks PRIMARY KEY (id),
            CONSTRAINT uq_resume_guard_checks_resume_id_resume_version
                UNIQUE (resume_id, resume_version),
            CONSTRAINT fk_resume_guard_checks_resume_id_resumes
                FOREIGN KEY (resume_id) REFERENCES app.resumes (id),
            CONSTRAINT fk_resume_guard_checks_application_id_applications
                FOREIGN KEY (application_id) REFERENCES app.applications (id),
            CONSTRAINT ck_resume_guard_checks_resume_version CHECK (resume_version >= 1),
            CONSTRAINT ck_resume_guard_checks_max_score CHECK (max_score BETWEEN 0 AND 1),
            CONSTRAINT ck_resume_guard_checks_windows CHECK (windows >= 0),
            CONSTRAINT ck_resume_guard_checks_windows_scored
                CHECK (windows_scored BETWEEN 0 AND windows),
            -- A score exists exactly when a window was scored.
            CONSTRAINT ck_resume_guard_checks_scored
                CHECK ((max_score IS NOT NULL) = (windows_scored > 0)),
            CONSTRAINT ck_resume_guard_checks_quarantined
                CHECK (jsonb_typeof(quarantined) = 'array'),
            CONSTRAINT ck_resume_guard_checks_source CHECK (source IN ({quoted(SOURCES)})),
            CONSTRAINT ck_resume_guard_checks_guard_model
                CHECK (char_length(guard_model) BETWEEN 1 AND {MODEL_MAX}),
            -- The model's name is kept exactly when the model judged it.
            CONSTRAINT ck_resume_guard_checks_model_source
                CHECK ((source = 'model') = (guard_model IS NOT NULL)),
            CONSTRAINT ck_resume_guard_checks_threshold CHECK (threshold > 0 AND threshold <= 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_resume_guard_checks_application_id "
        "ON app.resume_guard_checks (application_id)"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `resume_guard_checks_select`."""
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
