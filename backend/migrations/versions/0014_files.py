"""Files: the store for uploaded documents.

One row holds one distinct content: `sha256` is unique, so identical bytes are stored once, under
the name they were first uploaded with (the record that owns a file, such as a resume, keeps the
name it shows). A stored file never changes, so the table has no version and the app role may not
update it. The bytes are kept out of line and uncompressed (`STORAGE EXTERNAL`): PDF and DOCX
files are compressed already, and reading a row's other columns never touches them.

Row-level security: only the system reads, adds and deletes files. People reach a file only
through the record that owns it: the code checks their access to that record in their own
context, then reads the file as the system. Without a context nothing is visible.

No shared list learns a value from this revision.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The kinds a file may be, told from its content; the value is the type it is served with.
CONTENT_TYPES = (
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image/png",
    "image/jpeg",
    "text/markdown",
    "text/plain",
)
SHA256_BYTES = 32
# No file the platform stores is larger: 10 MiB.
MAX_SIZE_BYTES = 10 * 1024 * 1024
FILENAME_MAX = 120

# The context helper, as in the earlier revisions: a revision is a frozen copy, so it is
# repeated here rather than imported.
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")

# (table, command, condition). There is no UPDATE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.files", "SELECT", SYSTEM),
    ("app.files", "INSERT", SYSTEM),
    ("app.files", "DELETE", SYSTEM),
)


def upgrade() -> None:
    """Create the files table and its policies."""
    create_files()
    op.execute("ALTER TABLE app.files ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # Other bytes are another file: a stored one is never changed in place.
    op.execute("REVOKE UPDATE ON app.files FROM verve_app")


def downgrade() -> None:
    """Drop the files table; its policies go with it."""
    op.execute("DROP TABLE app.files")


def create_files() -> None:
    """Create the table of stored files, with their bytes kept out of line."""
    op.execute(
        f"""
        CREATE TABLE app.files (
            id uuid NOT NULL DEFAULT uuidv7(),
            sha256 bytea NOT NULL,
            content_type text NOT NULL,
            size_bytes integer NOT NULL,
            data bytea NOT NULL,
            filename text NOT NULL,
            uploaded_by uuid,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_files PRIMARY KEY (id),
            CONSTRAINT uq_files_sha256 UNIQUE (sha256),
            CONSTRAINT fk_files_uploaded_by_users
                FOREIGN KEY (uploaded_by) REFERENCES app.users (id),
            CONSTRAINT ck_files_sha256 CHECK (octet_length(sha256) = {SHA256_BYTES}),
            CONSTRAINT ck_files_content_type CHECK (content_type IN ({quoted(CONTENT_TYPES)})),
            CONSTRAINT ck_files_size_bytes CHECK (size_bytes BETWEEN 1 AND {MAX_SIZE_BYTES}),
            -- The size is the bytes' own, so it can be shown without reading them.
            CONSTRAINT ck_files_data CHECK (octet_length(data) = size_bytes),
            CONSTRAINT ck_files_filename
                CHECK (char_length(filename) BETWEEN 1 AND {FILENAME_MAX})
        )
        """
    )
    op.execute("ALTER TABLE app.files ALTER COLUMN data SET STORAGE EXTERNAL")


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `files_select`."""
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
