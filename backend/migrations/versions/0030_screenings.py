"""Screenings: batches, each application's scores and the evidence quoted for them.

HR asks for a batch: up to 60 of a job's applications, screened in the background against the
job's approved rubric. A job has at most one batch queued or running. Each application screened
gets a row in `screenings` (its total, 0 to 3, its flags, the rubric revision and the resume
version it used, the digest of the text the model saw, and which model, prompt and recording
answered), one row per criterion in `screening_scores` (the model's score and the score that
counts, which is 0 without a verified quote), and up to three quotes per criterion in
`screening_evidence`, each with what checking it against the resume found. A screening ranks and
flags; it never moves, rejects or hides an application.

A job may screen blind (`requisitions.blind_screening`): its screenings then see a redacted text
and its screening reads show a label instead of a name. A batch keeps the setting it was asked
with.

Row-level security, one policy per cell as in the earlier revisions: HR, admins, the system and
the job's hiring manager read a job's batches and screenings; the interview panel does not, so an
AI score never anchors an interviewer. Scores and evidence follow their screening. HR and admins
ask for batches; only the system writes their progress, the screenings, scores and evidence.
Scores and evidence are never changed, and nothing here is ever deleted.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030"
down_revision: str | Sequence[str] | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BATCH_STATUSES = ("queued", "running", "done", "partial", "failed")
ACTIVE_BATCH = ("queued", "running")
SCREENING_STATUSES = ("done", "failed")
FLAGS = (
    "injection_suspected",
    "must_have_unmet",
    "parse_failed",
    "no_evidence_any",
    "rationale_withheld",
    "guard_truncated",
)
SOURCES = ("live", "fake")
CASSETTE_USES = ("none", "hit", "recorded")
MATCHES = ("exact", "fuzzy", "none")
REJECTIONS = ("not_found", "too_short", "quarantined")
MAX_BATCH = 60
MAX_SCORE = 3
MAX_QUOTES = 3
QUOTE_MAX = 400
RATIONALE_MAX = 600
NAME_MAX = 60
ERROR_CODE_MAX = 60
MODEL_MAX = 100
PROMPT_ID_MAX = 100

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


def hiring_manager_of(table: str) -> str:
    """Return the condition "I am the hiring manager of the row's requisition"."""
    mine = f"r.id = {table}.requisition_id AND r.hiring_manager_id = {ME}"
    # Built only from this module's constants; nothing here comes from input.
    return f"EXISTS (SELECT 1 FROM app.requisitions r WHERE {mine})"  # noqa: S608


def visible_screening(table: str) -> str:
    """Return the condition "the row's screening is one the caller may read"."""
    # The subquery sees only the screenings the caller's own policies there let through.
    return f"EXISTS (SELECT 1 FROM app.screenings s WHERE s.id = {table}.screening_id)"  # noqa: S608


SYSTEM = role_in("system")
PEOPLE_ADMINS = role_in("hr", "admin", "system")

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. A missing
# command has no policy: its privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    (
        "app.screening_batches",
        "SELECT",
        f"{PEOPLE_ADMINS} OR {hiring_manager_of('screening_batches')}",
    ),
    ("app.screening_batches", "INSERT", role_in("hr", "admin")),
    ("app.screening_batches", "UPDATE", SYSTEM),
    ("app.screenings", "SELECT", f"{PEOPLE_ADMINS} OR {hiring_manager_of('screenings')}"),
    ("app.screenings", "INSERT", SYSTEM),
    ("app.screenings", "UPDATE", SYSTEM),
    ("app.screening_scores", "SELECT", visible_screening("screening_scores")),
    ("app.screening_scores", "INSERT", SYSTEM),
    ("app.screening_evidence", "SELECT", visible_screening("screening_evidence")),
    ("app.screening_evidence", "INSERT", SYSTEM),
)
TABLES = (
    "app.screening_batches",
    "app.screenings",
    "app.screening_scores",
    "app.screening_evidence",
)
# What the app role may not do at all.
REVOKED = (
    ("app.screening_batches", "DELETE"),
    ("app.screenings", "DELETE"),
    ("app.screening_scores", "UPDATE, DELETE"),
    ("app.screening_evidence", "UPDATE, DELETE"),
)


def upgrade() -> None:
    """Add the jobs' blind setting, then create the screenings, their policies and privileges."""
    op.execute(
        "ALTER TABLE app.requisitions ADD COLUMN blind_screening boolean NOT NULL DEFAULT false"
    )
    create_batches()
    create_screenings()
    create_scores()
    create_evidence()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    for table, privileges in REVOKED:
        op.execute(f"REVOKE {privileges} ON {table} FROM verve_app")


def downgrade() -> None:
    """Drop the screenings, then the jobs' blind setting."""
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("ALTER TABLE app.requisitions DROP COLUMN blind_screening")


def create_batches() -> None:
    """Create the batches; a job has at most one queued or running."""
    op.execute(
        f"""
        CREATE TABLE app.screening_batches (
            id uuid NOT NULL DEFAULT uuidv7(),
            requisition_id uuid NOT NULL,
            rubric_id uuid NOT NULL,
            requested_by uuid NOT NULL,
            status text NOT NULL,
            blind boolean NOT NULL,
            application_ids uuid[] NOT NULL,
            total smallint NOT NULL,
            done smallint NOT NULL DEFAULT 0,
            failed smallint NOT NULL DEFAULT 0,
            started_at timestamptz,
            finished_at timestamptz,
            error_code text,{ENTITY_COLUMNS},
            CONSTRAINT pk_screening_batches PRIMARY KEY (id),
            CONSTRAINT fk_screening_batches_requisition_id_requisitions
                FOREIGN KEY (requisition_id) REFERENCES app.requisitions (id),
            CONSTRAINT fk_screening_batches_rubric_id_job_rubrics
                FOREIGN KEY (rubric_id) REFERENCES app.job_rubrics (id),
            CONSTRAINT fk_screening_batches_requested_by_users
                FOREIGN KEY (requested_by) REFERENCES app.users (id),
            CONSTRAINT ck_screening_batches_status CHECK (status IN ({quoted(BATCH_STATUSES)})),
            CONSTRAINT ck_screening_batches_total CHECK (total BETWEEN 1 AND {MAX_BATCH}),
            -- The applications it screens, in the order they applied: one per screening.
            CONSTRAINT ck_screening_batches_application_ids
                CHECK (cardinality(application_ids) = total),
            CONSTRAINT ck_screening_batches_done CHECK (done >= 0),
            CONSTRAINT ck_screening_batches_failed CHECK (failed >= 0),
            CONSTRAINT ck_screening_batches_progress CHECK (done + failed <= total),
            CONSTRAINT ck_screening_batches_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            CONSTRAINT ck_screening_batches_started
                CHECK (status = 'queued' OR started_at IS NOT NULL),
            CONSTRAINT ck_screening_batches_finished
                CHECK ((finished_at IS NOT NULL) = (status NOT IN ({quoted(ACTIVE_BATCH)})))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_screening_batches_requisition_id_active "
        f"ON app.screening_batches (requisition_id) WHERE status IN ({quoted(ACTIVE_BATCH)})"
    )
    op.execute(
        "CREATE INDEX ix_screening_batches_requisition_id_created_at "
        "ON app.screening_batches (requisition_id, created_at DESC)"
    )


def create_screenings() -> None:
    """Create the screenings and the indexes that rank a job's and find an application's."""
    op.execute(
        f"""
        CREATE TABLE app.screenings (
            id uuid NOT NULL DEFAULT uuidv7(),
            batch_id uuid NOT NULL,
            application_id uuid NOT NULL,
            requisition_id uuid NOT NULL,
            rubric_id uuid NOT NULL,
            rubric_revision integer NOT NULL,
            resume_id uuid NOT NULL,
            resume_version integer NOT NULL,
            status text NOT NULL,
            blind boolean NOT NULL,
            total numeric(4,2),
            flags text[] NOT NULL DEFAULT '{{}}',
            screened_text_sha256 char(64) NOT NULL,
            total_years numeric(4,1),
            model text,
            prompt_id text NOT NULL,
            prompt_version integer NOT NULL,
            request_sha256 char(64),
            source text,
            cassette text,
            screened_at timestamptz NOT NULL,
            error_code text,{ENTITY_COLUMNS},
            CONSTRAINT pk_screenings PRIMARY KEY (id),
            CONSTRAINT uq_screenings_batch_id_application_id UNIQUE (batch_id, application_id),
            CONSTRAINT fk_screenings_batch_id_screening_batches
                FOREIGN KEY (batch_id) REFERENCES app.screening_batches (id),
            CONSTRAINT fk_screenings_application_id_applications
                FOREIGN KEY (application_id) REFERENCES app.applications (id),
            CONSTRAINT fk_screenings_requisition_id_requisitions
                FOREIGN KEY (requisition_id) REFERENCES app.requisitions (id),
            CONSTRAINT fk_screenings_rubric_id_job_rubrics
                FOREIGN KEY (rubric_id) REFERENCES app.job_rubrics (id),
            CONSTRAINT fk_screenings_resume_id_resumes
                FOREIGN KEY (resume_id) REFERENCES app.resumes (id),
            CONSTRAINT ck_screenings_rubric_revision CHECK (rubric_revision >= 1),
            CONSTRAINT ck_screenings_resume_version CHECK (resume_version >= 1),
            CONSTRAINT ck_screenings_status CHECK (status IN ({quoted(SCREENING_STATUSES)})),
            CONSTRAINT ck_screenings_total CHECK (total BETWEEN 0 AND {MAX_SCORE}),
            -- A screening that finished has a total; one that failed has none.
            CONSTRAINT ck_screenings_done CHECK ((status = 'done') = (total IS NOT NULL)),
            CONSTRAINT ck_screenings_flags CHECK (flags <@ ARRAY[{quoted(FLAGS)}]::text[]),
            CONSTRAINT ck_screenings_screened_text_sha256
                CHECK (screened_text_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_screenings_total_years CHECK (total_years >= 0),
            CONSTRAINT ck_screenings_model CHECK (char_length(model) BETWEEN 1 AND {MODEL_MAX}),
            CONSTRAINT ck_screenings_prompt_id
                CHECK (char_length(prompt_id) BETWEEN 1 AND {PROMPT_ID_MAX}),
            CONSTRAINT ck_screenings_prompt_version CHECK (prompt_version >= 1),
            CONSTRAINT ck_screenings_request_sha256
                CHECK (request_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_screenings_source CHECK (source IN ({quoted(SOURCES)})),
            CONSTRAINT ck_screenings_cassette CHECK (cassette IN ({quoted(CASSETTE_USES)})),
            CONSTRAINT ck_screenings_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            CONSTRAINT ck_screenings_failed
                CHECK ((status = 'failed') = (error_code IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_screenings_requisition_id_total "
        "ON app.screenings (requisition_id, total DESC NULLS LAST)"
    )
    op.execute(
        "CREATE INDEX ix_screenings_application_id_screened_at "
        "ON app.screenings (application_id, screened_at DESC)"
    )


def create_scores() -> None:
    """Create the scores: one per criterion of a screening, never changed."""
    op.execute(
        f"""
        CREATE TABLE app.screening_scores (
            screening_id uuid NOT NULL,
            criterion_id text NOT NULL,
            ordinal smallint NOT NULL,
            name text NOT NULL,
            weight smallint NOT NULL,
            must_have boolean NOT NULL,
            model_score smallint NOT NULL,
            score smallint NOT NULL,
            no_evidence boolean NOT NULL,
            rationale text NOT NULL,
            CONSTRAINT pk_screening_scores PRIMARY KEY (screening_id, criterion_id),
            CONSTRAINT fk_screening_scores_screening_id_screenings
                FOREIGN KEY (screening_id) REFERENCES app.screenings (id) ON DELETE CASCADE,
            CONSTRAINT ck_screening_scores_criterion_id CHECK (criterion_id ~ '^c[1-8]$'),
            CONSTRAINT ck_screening_scores_ordinal CHECK (ordinal BETWEEN 1 AND 8),
            CONSTRAINT ck_screening_scores_name CHECK (char_length(name) BETWEEN 1 AND {NAME_MAX}),
            CONSTRAINT ck_screening_scores_weight CHECK (weight BETWEEN 1 AND 100),
            CONSTRAINT ck_screening_scores_model_score
                CHECK (model_score BETWEEN 0 AND {MAX_SCORE}),
            CONSTRAINT ck_screening_scores_score CHECK (score BETWEEN 0 AND {MAX_SCORE}),
            CONSTRAINT ck_screening_scores_rationale
                CHECK (char_length(rationale) <= {RATIONALE_MAX}),
            -- A criterion without a verified quote counts for nothing.
            CONSTRAINT ck_screening_scores_no_evidence CHECK (NOT no_evidence OR score = 0)
        )
        """
    )


def create_evidence() -> None:
    """Create the evidence: up to three quotes per criterion, each with its verdict."""
    op.execute(
        f"""
        CREATE TABLE app.screening_evidence (
            screening_id uuid NOT NULL,
            criterion_id text NOT NULL,
            ordinal smallint NOT NULL,
            quote text NOT NULL,
            verified boolean NOT NULL,
            match text NOT NULL,
            similarity numeric(4,3),
            span_start integer,
            span_end integer,
            rejected_because text,
            CONSTRAINT pk_screening_evidence PRIMARY KEY (screening_id, criterion_id, ordinal),
            CONSTRAINT fk_screening_evidence_screening_id_screenings
                FOREIGN KEY (screening_id) REFERENCES app.screenings (id) ON DELETE CASCADE,
            CONSTRAINT ck_screening_evidence_ordinal CHECK (ordinal BETWEEN 1 AND {MAX_QUOTES}),
            CONSTRAINT ck_screening_evidence_quote
                CHECK (char_length(quote) BETWEEN 1 AND {QUOTE_MAX}),
            CONSTRAINT ck_screening_evidence_match CHECK (match IN ({quoted(MATCHES)})),
            CONSTRAINT ck_screening_evidence_similarity CHECK (similarity BETWEEN 0 AND 1),
            CONSTRAINT ck_screening_evidence_span CHECK (span_start >= 0 AND span_end > span_start),
            CONSTRAINT ck_screening_evidence_rejected_because
                CHECK (rejected_because IN ({quoted(REJECTIONS)})),
            -- A quote counts exactly when it was found where it may be, and nothing rejected it.
            CONSTRAINT ck_screening_evidence_verified CHECK (
                verified = (span_start IS NOT NULL AND span_end > span_start
                    AND rejected_because IS NULL)
            )
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `screenings_select`."""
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
