"""Resumes: the document attached to an application, and the text read out of it.

An application has at most one resume; a new upload replaces it, so the row stays and its
version counts the uploads. The file itself lives in `app.files`, possibly shared with another
resume of the same bytes; `filename` here is the name this application shows. A job reads the
text out of the file after each upload: `parse_status` is `pending` until it has, then `parsed`
with the text, or `empty`, `encrypted`, `unreadable` or `timed_out` without it. CHECKs keep the
text and the time it was read in step with the status.

Row-level security, one policy per cell as in the earlier revisions: whoever may see the
application sees its resume (HR and admins all of them, a hiring manager those of their jobs, a
panelist those of the applications they interview for), because the policy asks
`app.applications` under the caller's own policies there. HR and admins upload and replace
resumes; the careers form and the extraction job do it as the system. Resumes are replaced,
never deleted.

The revision also adds `resume.uploaded` to the outbox's topics. It only starts the resume's text
extraction, so like `payroll.compute_requested` it is no kind of notification or email, and
nobody's email preferences change.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EARLIER_TOPICS = (
    "leave.requested",
    "leave.decided",
    "leave.cancelled",
    "leave.withdrawn",
    "regularisation.requested",
    "regularisation.decided",
    "approval.reminder",
    "employee.exited",
    "payroll.compute_requested",
    "payroll.computed",
    "payroll.review_requested",
    "payroll.decided",
    "payslip.released",
    "bank_change.requested",
    "bank_change.decided",
    "review.self_submitted",
    "review.completed",
    "announcement.published",
    "requisition.requested",
    "requisition.decided",
    "application.received",
    "interview.scheduled",
    "interview.cancelled",
    "scorecard.submitted",
)
NEW_TOPICS = ("resume.uploaded",)
# Each starts a job; nobody is notified of them.
INTERNAL_TOPICS = ("payroll.compute_requested", "resume.uploaded")
KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)

# A resume is a PDF or a DOCX: two of the kinds a stored file may be.
CONTENT_TYPES = (
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
)
PARSE_STATUSES = ("pending", "parsed", "empty", "encrypted", "unreadable", "timed_out")
# 5 MiB.
MAX_SIZE_BYTES = 5 * 1024 * 1024
FILENAME_MAX = 120
PARSE_ERROR_MAX = 200
TEXT_MAX = 50_000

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


PEOPLE_ADMINS = role_in("hr", "admin", "system")
# The subquery sees only the applications the caller's own policies there let through.
VISIBLE_APPLICATION = (
    "EXISTS (SELECT 1 FROM app.applications a WHERE a.id = resumes.application_id)"
)

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. There is
# no DELETE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.resumes", "SELECT", f"{PEOPLE_ADMINS} OR {VISIBLE_APPLICATION}"),
    ("app.resumes", "INSERT", PEOPLE_ADMINS),
    ("app.resumes", "UPDATE", PEOPLE_ADMINS),
)


def upgrade() -> None:
    """Widen the topics (the notification kinds stay as they are), then create the resumes."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, KINDS)
    create_resumes()
    op.execute("ALTER TABLE app.resumes ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # A new upload replaces a resume; erasing a candidate's data is not part of this version.
    op.execute("REVOKE DELETE ON app.resumes FROM verve_app")


def downgrade() -> None:
    """Drop the resumes, then narrow the topics; events of the topic go with them."""
    op.execute("DROP TABLE app.resumes")
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, KINDS)


def create_resumes() -> None:
    """Create the resumes and the indexes that find a file's resumes and the pending ones."""
    op.execute(
        f"""
        CREATE TABLE app.resumes (
            id uuid NOT NULL DEFAULT uuidv7(),
            application_id uuid NOT NULL,
            file_id uuid NOT NULL,
            filename text NOT NULL,
            content_type text NOT NULL,
            size_bytes integer NOT NULL,
            parse_status text NOT NULL,
            parse_error text,
            text text,
            text_truncated boolean NOT NULL DEFAULT false,
            pages smallint,
            parsed_at timestamptz,
            uploaded_by uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_resumes PRIMARY KEY (id),
            CONSTRAINT uq_resumes_application_id UNIQUE (application_id),
            CONSTRAINT fk_resumes_application_id_applications
                FOREIGN KEY (application_id) REFERENCES app.applications (id),
            CONSTRAINT fk_resumes_file_id_files FOREIGN KEY (file_id) REFERENCES app.files (id),
            CONSTRAINT fk_resumes_uploaded_by_users
                FOREIGN KEY (uploaded_by) REFERENCES app.users (id),
            CONSTRAINT ck_resumes_filename
                CHECK (char_length(filename) BETWEEN 1 AND {FILENAME_MAX}),
            CONSTRAINT ck_resumes_content_type CHECK (content_type IN ({quoted(CONTENT_TYPES)})),
            CONSTRAINT ck_resumes_size_bytes CHECK (size_bytes BETWEEN 1 AND {MAX_SIZE_BYTES}),
            CONSTRAINT ck_resumes_parse_status
                CHECK (parse_status IN ({quoted(PARSE_STATUSES)})),
            CONSTRAINT ck_resumes_parse_error
                CHECK (char_length(parse_error) <= {PARSE_ERROR_MAX}),
            CONSTRAINT ck_resumes_text CHECK (char_length(text) <= {TEXT_MAX}),
            CONSTRAINT ck_resumes_pages CHECK (pages >= 0),
            -- There is text exactly when it was read; an empty or unreadable file has none.
            CONSTRAINT ck_resumes_parsed_text
                CHECK ((parse_status = 'parsed') = (text IS NOT NULL)),
            -- Every outcome of reading the file, text or not, records when it came.
            CONSTRAINT ck_resumes_parsed_at
                CHECK ((parse_status = 'pending') = (parsed_at IS NULL))
        )
        """
    )
    # The nightly prune looks for files no resume points to.
    op.execute("CREATE INDEX ix_resumes_file_id ON app.resumes (file_id)")
    op.execute(
        "CREATE INDEX ix_resumes_id_pending ON app.resumes (id) WHERE parse_status = 'pending'"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `resumes_select`."""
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


def set_check(table: str, name: str, condition: str) -> None:
    """Replace the CHECK constraint `name` of `table` with one on `condition`."""
    op.execute(
        f"ALTER TABLE {table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({condition})"
    )


def set_topics(topics: Sequence[str], kinds: Sequence[str]) -> None:
    """Let the outbox hold `topics`, and notifications, emails and preferences `kinds`."""
    kind_array = f"ARRAY[{quoted(kinds)}]::text[]"
    set_check("app.domain_events", "ck_domain_events_topic", f"topic IN ({quoted(topics)})")
    set_check("app.notifications", "ck_notifications_kind", f"kind IN ({quoted(kinds)})")
    set_check("app.email_outbox", "ck_email_outbox_kind", f"kind IN ({quoted(kinds)})")
    set_check(
        "app.notification_preferences",
        "ck_notification_preferences_email_kinds",
        f"email_kinds <@ {kind_array}",
    )
    op.execute(
        "ALTER TABLE app.notification_preferences "
        f"ALTER COLUMN email_kinds SET DEFAULT {kind_array}"
    )


def remove_topics(topics: Sequence[str]) -> None:
    """Delete the events, notifications and emails of `topics`, and forget them as preferences."""
    listed = quoted(topics)
    for table, column in (
        ("app.domain_events", "topic"),
        ("app.notifications", "kind"),
        ("app.email_outbox", "kind"),
    ):
        op.execute(f"DELETE FROM {table} WHERE {column} IN ({listed})")  # noqa: S608
    kinds = "email_kinds"
    for topic in topics:
        kinds = f"array_remove({kinds}, '{topic}')"
    op.execute(f"UPDATE app.notification_preferences SET email_kinds = {kinds}")  # noqa: S608
