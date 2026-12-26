"""Resume profiles: the structured profile parsed from each version of a resume's text.

The screening job parses a resume once per upload (`resume_version` is the resume's version when
it was parsed, so a replaced resume is parsed again) and stores the outcome here: `parsed` with
the profile, or `failed` with an error code. The contact details (name, emails, phones, links,
city) are personal data and sit in their own column, so the profile can be shown or sent without
them. The total years of experience are worked out by code from the dated roles, never by the
model; a resume without a dated role has none, and a note says why. Each row records the model,
prompt and request digest that produced it, and whether the answer came from the live providers
or the fake one.

Row-level security, one policy per cell as in the earlier revisions: whoever may read the resume
reads its profile (the subquery sees only the resumes the caller's own policies let through);
only the system writes profiles; none is ever deleted.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = ("parsed", "failed")
SOURCES = ("live", "fake")
YEARS_NOTE_MAX = 200
ERROR_CODE_MAX = 60
MODEL_MAX = 100
PROMPT_ID_MAX = 100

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
VISIBLE_RESUME = "EXISTS (SELECT 1 FROM app.resumes r WHERE r.id = resume_profiles.resume_id)"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. There is
# no DELETE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.resume_profiles", "SELECT", VISIBLE_RESUME),
    ("app.resume_profiles", "INSERT", SYSTEM),
    ("app.resume_profiles", "UPDATE", SYSTEM),
)


def upgrade() -> None:
    """Create the resume profiles, their policies and privileges."""
    create_resume_profiles()
    op.execute("ALTER TABLE app.resume_profiles ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE DELETE ON app.resume_profiles FROM verve_app")


def downgrade() -> None:
    """Drop the resume profiles."""
    op.execute("DROP TABLE app.resume_profiles")


def create_resume_profiles() -> None:
    """Create the profiles and the index that finds an application's profiles."""
    op.execute(
        f"""
        CREATE TABLE app.resume_profiles (
            id uuid NOT NULL DEFAULT uuidv7(),
            resume_id uuid NOT NULL,
            resume_version integer NOT NULL,
            application_id uuid NOT NULL,
            status text NOT NULL,
            profile jsonb,
            contact jsonb,
            total_years numeric(4,1),
            years_note text,
            model text,
            prompt_id text,
            prompt_version integer,
            request_sha256 char(64),
            source text,
            error_code text,
            parsed_at timestamptz NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_resume_profiles PRIMARY KEY (id),
            CONSTRAINT uq_resume_profiles_resume_id_resume_version
                UNIQUE (resume_id, resume_version),
            CONSTRAINT fk_resume_profiles_resume_id_resumes
                FOREIGN KEY (resume_id) REFERENCES app.resumes (id),
            CONSTRAINT fk_resume_profiles_application_id_applications
                FOREIGN KEY (application_id) REFERENCES app.applications (id),
            CONSTRAINT ck_resume_profiles_resume_version CHECK (resume_version >= 1),
            CONSTRAINT ck_resume_profiles_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_resume_profiles_profile_object
                CHECK (jsonb_typeof(profile) = 'object'),
            CONSTRAINT ck_resume_profiles_contact_object
                CHECK (jsonb_typeof(contact) = 'object'),
            -- A profile exists exactly when the parse worked.
            CONSTRAINT ck_resume_profiles_parsed
                CHECK ((status = 'parsed') = (profile IS NOT NULL)),
            CONSTRAINT ck_resume_profiles_total_years CHECK (total_years >= 0),
            CONSTRAINT ck_resume_profiles_years_note
                CHECK (char_length(years_note) BETWEEN 1 AND {YEARS_NOTE_MAX}),
            CONSTRAINT ck_resume_profiles_model
                CHECK (char_length(model) BETWEEN 1 AND {MODEL_MAX}),
            CONSTRAINT ck_resume_profiles_prompt_id
                CHECK (char_length(prompt_id) BETWEEN 1 AND {PROMPT_ID_MAX}),
            CONSTRAINT ck_resume_profiles_prompt_version CHECK (prompt_version >= 1),
            CONSTRAINT ck_resume_profiles_request_sha256
                CHECK (request_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_resume_profiles_source CHECK (source IN ({quoted(SOURCES)})),
            CONSTRAINT ck_resume_profiles_error_code
                CHECK (char_length(error_code) BETWEEN 1 AND {ERROR_CODE_MAX}),
            CONSTRAINT ck_resume_profiles_failed
                CHECK ((status = 'failed') = (error_code IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_resume_profiles_application_id ON app.resume_profiles (application_id)"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `resume_profiles_select`."""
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
