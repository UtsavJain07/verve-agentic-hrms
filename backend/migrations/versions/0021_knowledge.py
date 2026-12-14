"""Knowledge: policy documents, their versions and the passages search reads.

A document is a policy in the library, known by a stable key (`leave-policy`), with a category,
an owner and an audience: roles, departments and offices, each list empty for "everyone". Its
versions are uploads of the policy's file. A version is a draft until it is published, then in
effect from its date; a newer version that takes effect supersedes it, and archiving the document
archives every version. A document has at most one draft, and at most one published version per
effective date. Ingestion reads a version's file into its canonical text and blocks, cuts the text
into passages (chunks) with a contextual header each, and embeds them. Once a version is no
longer a draft, what was uploaded and read stays as it is: a trigger raises SQLSTATE `VR001` on
any change to it, and lets the status move only forward.

Passages carry copies of their document's audience and of their version's "published", so
search filters them without a join while it walks the vector index (HNSW, cosine) or the keyword
index (GIN over a weighted `tsvector` of header and content). A trigger keeps what a passage says
as it was written; only its vector, the vector's model, the published flag and the audience move.

Row-level security, one policy per cell as in the earlier revisions:
- HR, admins and the system manage the library: they read every document, version and passage,
  drafts and archived ones included, and write documents and versions; they delete drafts only;
  only the system deletes a document (a discarded draft of a policy never published);
- everyone else who is signed in reads a document while it is listed and they are in its
  audience, its published versions, and the published passages of documents meant for them;
- only the system writes passages: ingestion adds them, and publishing, archiving and audience
  changes rewrite their flags inside a system block once the caller's permission was checked.
A transaction with no context reads nothing, not even a document meant for everyone. No policy
looks at a table whose own policies look back: documents read no other table, versions read
documents, and passages read none.

The revision also widens the lists these tables share with earlier revisions. `document.uploaded`
joins the outbox's topics: it only starts a document's ingestion, so like
`payroll.compute_requested` and `resume.uploaded` it is no kind of notification or email.
`document.ingested` joins both the topics and the kinds of notifications, emails and email
preferences (the uploader hears that a version is ready, or why it could not be read), and
everyone who chose their email kinds gets it, as a new user would.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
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
    "resume.uploaded",
    "offer.sent",
    "offer.decided",
    "application.hired",
    "checklist.created",
    "checklist.task_overdue",
)
NEW_TOPICS = ("document.uploaded", "document.ingested")
# Each starts a job; nobody is notified of them.
INTERNAL_TOPICS = ("payroll.compute_requested", "resume.uploaded", "document.uploaded")
EARLIER_KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)
NEW_KINDS = tuple(topic for topic in NEW_TOPICS if topic not in INTERNAL_TOPICS)

CATEGORIES = (
    "leave",
    "attendance",
    "remote_work",
    "travel_expense",
    "conduct",
    "benefits",
    "payroll",
    "it_security",
    "on_call",
    "management",
    "compensation",
    "office",
    "onboarding",
    "general",
)
AUDIENCE_ROLES = ("employee", "manager", "hr", "admin")
# An audience names at most this many departments, and as many offices.
MAX_AUDIENCE_PLACES = 20
VERSION_STATUSES = ("draft", "published", "superseded", "archived")
INGEST_STATUSES = ("queued", "parsing", "chunking", "embedding", "indexed", "failed")
# The kinds of `app.files` a policy may be: PDF, DOCX, Markdown and plain text.
CONTENT_TYPES = (
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/markdown",
    "text/plain",
)
MAX_SIZE_BYTES = 5 * 1024 * 1024
FILENAME_MAX = 120
MAX_TEXT_CHARACTERS = 300_000
# A passage's header and body together fit the embedding model's input with room to spare.
MAX_CHUNK_TOKENS = 440
# The status moves a version makes once it is no longer a draft.
MOVES = (
    ("published", "superseded"),
    ("published", "archived"),
    ("superseded", "archived"),
)
# What was uploaded and read: final once a version is published.
FINAL_VERSION_COLUMNS = (
    "document_id",
    "number",
    "title",
    "effective_from",
    "file_id",
    "filename",
    "content_type",
    "size_bytes",
    "pages",
    "text",
    "blocks",
)
# What a passage says and where it comes from: final once written.
FINAL_CHUNK_COLUMNS = (
    "version_id",
    "document_id",
    "ordinal",
    "section_path",
    "page",
    "char_start",
    "char_end",
    "lead_chars",
    "header",
    "content",
    "token_count",
    "created_at",
)

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""
AUDIENCE_COLUMNS = """
            acl_roles text[] NOT NULL DEFAULT '{}',
            acl_departments uuid[] NOT NULL DEFAULT '{}',
            acl_locations uuid[] NOT NULL DEFAULT '{}',"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
# Someone is signed in, or the system acts; a transaction with no context is neither.
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"
# The roles holding `knowledge.manage`, and the system.
KNOWLEDGE_MANAGERS = role_in("hr", "admin", "system")
# Scalar subqueries, evaluated once per query; every signed-in person reads `employees`.
MY_DEPARTMENT = f"(SELECT e.department_id FROM app.employees e WHERE e.id = {ME})"  # noqa: S608
MY_LOCATION = f"(SELECT e.location_id FROM app.employees e WHERE e.id = {ME})"  # noqa: S608


def audience(table: str) -> str:
    """Return the condition "the caller is in the audience `table`'s ACL arrays describe"."""
    return (
        f"(cardinality({table}.acl_roles) = 0 OR {ROLE} = ANY ({table}.acl_roles)) "
        f"AND (cardinality({table}.acl_departments) = 0 "
        f"OR {MY_DEPARTMENT} = ANY ({table}.acl_departments)) "
        f"AND (cardinality({table}.acl_locations) = 0 "
        f"OR {MY_LOCATION} = ANY ({table}.acl_locations))"
    )


def reader(table: str) -> str:
    """Return the condition "someone signed in, in the audience of `table`'s row"."""
    return f"{SIGNED_IN} AND {audience(table)}"


# A version follows its document; the subquery sees only the documents the caller may see.
VISIBLE_DOCUMENT = (
    "EXISTS (SELECT 1 FROM app.documents d WHERE d.id = document_versions.document_id)"
)

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    (
        "app.documents",
        "SELECT",
        f"{KNOWLEDGE_MANAGERS} OR (listed AND {reader('documents')})",
    ),
    ("app.documents", "INSERT", KNOWLEDGE_MANAGERS),
    ("app.documents", "UPDATE", KNOWLEDGE_MANAGERS),
    # People archive documents; only discarding a never-published draft removes one.
    ("app.documents", "DELETE", SYSTEM),
    (
        "app.document_versions",
        "SELECT",
        f"{KNOWLEDGE_MANAGERS} OR (status = 'published' AND {VISIBLE_DOCUMENT})",
    ),
    ("app.document_versions", "INSERT", KNOWLEDGE_MANAGERS),
    ("app.document_versions", "UPDATE", KNOWLEDGE_MANAGERS),
    ("app.document_versions", "DELETE", f"{KNOWLEDGE_MANAGERS} AND status = 'draft'"),
    (
        "app.document_chunks",
        "SELECT",
        f"{KNOWLEDGE_MANAGERS} OR (published AND {reader('document_chunks')})",
    ),
    ("app.document_chunks", "INSERT", SYSTEM),
    ("app.document_chunks", "UPDATE", SYSTEM),
    ("app.document_chunks", "DELETE", SYSTEM),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))


def upgrade() -> None:
    """Widen the shared lists, then create the tables, their guards, indexes and policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    create_documents()
    create_versions()
    create_chunks()
    create_version_guard()
    create_chunk_guard()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))


def downgrade() -> None:
    """Drop the tables and their guards, then narrow the lists again.

    Rows of what this revision added go with them.
    """
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION app.document_chunk_guard()")
    op.execute("DROP FUNCTION app.document_version_guard()")
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def audience_checks(table: str) -> str:
    """Return the CHECK constraints of an ACL copy: known roles, few places, no NULL elements."""
    roles = (
        f"CONSTRAINT ck_{table}_acl_roles "
        f"CHECK (acl_roles <@ ARRAY[{quoted(AUDIENCE_ROLES)}]::text[])"
    )
    places = [
        f"CONSTRAINT ck_{table}_{column} CHECK (cardinality({column}) <= "
        f"{MAX_AUDIENCE_PLACES} AND array_position({column}, NULL) IS NULL)"
        for column in ("acl_departments", "acl_locations")
    ]
    return ",\n            ".join([roles, *places])


def create_documents() -> None:
    """Create the documents: one row per policy, whatever its versions."""
    op.execute(
        f"""
        CREATE TABLE app.documents (
            id uuid NOT NULL DEFAULT uuidv7(),
            doc_key text NOT NULL,
            title text NOT NULL,
            category text NOT NULL,{AUDIENCE_COLUMNS}
            listed boolean NOT NULL DEFAULT false,
            owner_id uuid,
            archived_at timestamptz,
            created_by uuid NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_documents PRIMARY KEY (id),
            CONSTRAINT uq_documents_doc_key UNIQUE (doc_key),
            CONSTRAINT fk_documents_owner_id_employees
                FOREIGN KEY (owner_id) REFERENCES app.employees (id),
            CONSTRAINT fk_documents_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            -- Lower-case words joined by single hyphens, such as `leave-policy`.
            CONSTRAINT ck_documents_doc_key CHECK (
                char_length(doc_key) BETWEEN 3 AND 60
                AND doc_key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'
            ),
            CONSTRAINT ck_documents_title CHECK (char_length(title) BETWEEN 3 AND 160),
            CONSTRAINT ck_documents_category CHECK (category IN ({quoted(CATEGORIES)})),
            {audience_checks("documents")},
            -- An archived document has no published version left, so it is never listed.
            CONSTRAINT ck_documents_archived_at CHECK (archived_at IS NULL OR NOT listed)
        )
        """
    )
    op.execute("CREATE INDEX ix_documents_category ON app.documents (category)")
    op.execute("CREATE INDEX ix_documents_listed ON app.documents (listed)")


def create_versions() -> None:
    """Create the versions: each upload of a policy's file, and what ingestion read from it."""
    op.execute(
        f"""
        CREATE TABLE app.document_versions (
            id uuid NOT NULL DEFAULT uuidv7(),
            document_id uuid NOT NULL,
            number smallint NOT NULL,
            title text NOT NULL,
            status text NOT NULL,
            effective_from date NOT NULL,
            file_id uuid NOT NULL,
            filename text NOT NULL,
            content_type text NOT NULL,
            size_bytes integer NOT NULL,
            pages smallint,
            text text,
            blocks jsonb,
            ingest_status text NOT NULL,
            ingest_error text,
            ingest_counts jsonb NOT NULL DEFAULT '{{}}',
            ingest_started_at timestamptz,
            ingest_finished_at timestamptz,
            chunk_count smallint NOT NULL DEFAULT 0,
            embedded_count smallint NOT NULL DEFAULT 0,
            embedding_model text,
            change_note text,
            uploaded_by uuid NOT NULL,
            published_at timestamptz,
            published_by uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_document_versions PRIMARY KEY (id),
            CONSTRAINT uq_document_versions_document_id_number UNIQUE (document_id, number),
            CONSTRAINT fk_document_versions_document_id_documents
                FOREIGN KEY (document_id) REFERENCES app.documents (id),
            CONSTRAINT fk_document_versions_file_id_files
                FOREIGN KEY (file_id) REFERENCES app.files (id),
            CONSTRAINT fk_document_versions_uploaded_by_users
                FOREIGN KEY (uploaded_by) REFERENCES app.users (id),
            CONSTRAINT fk_document_versions_published_by_users
                FOREIGN KEY (published_by) REFERENCES app.users (id),
            CONSTRAINT ck_document_versions_number CHECK (number >= 1),
            CONSTRAINT ck_document_versions_title CHECK (char_length(title) BETWEEN 3 AND 160),
            CONSTRAINT ck_document_versions_status
                CHECK (status IN ({quoted(VERSION_STATUSES)})),
            CONSTRAINT ck_document_versions_filename
                CHECK (char_length(filename) BETWEEN 1 AND {FILENAME_MAX}),
            CONSTRAINT ck_document_versions_content_type
                CHECK (content_type IN ({quoted(CONTENT_TYPES)})),
            CONSTRAINT ck_document_versions_size_bytes
                CHECK (size_bytes BETWEEN 1 AND {MAX_SIZE_BYTES}),
            CONSTRAINT ck_document_versions_pages CHECK (pages >= 0),
            CONSTRAINT ck_document_versions_text_length
                CHECK (char_length(text) <= {MAX_TEXT_CHARACTERS}),
            -- The blocks index into the text: both are there, or neither.
            CONSTRAINT ck_document_versions_blocks CHECK (
                (text IS NULL) = (blocks IS NULL) AND jsonb_typeof(blocks) = 'array'
            ),
            CONSTRAINT ck_document_versions_ingest_status
                CHECK (ingest_status IN ({quoted(INGEST_STATUSES)})),
            CONSTRAINT ck_document_versions_ingest_error
                CHECK ((ingest_status = 'failed') = (ingest_error IS NOT NULL)),
            CONSTRAINT ck_document_versions_ingest_error_length
                CHECK (char_length(ingest_error) BETWEEN 1 AND 300),
            CONSTRAINT ck_document_versions_ingest_counts
                CHECK (jsonb_typeof(ingest_counts) = 'object'),
            -- Ingestion starts when the job picks the version up, and ends indexed or failed.
            CONSTRAINT ck_document_versions_ingest_started_at
                CHECK ((ingest_status = 'queued') = (ingest_started_at IS NULL)),
            CONSTRAINT ck_document_versions_ingest_finished_at CHECK (
                (ingest_status IN ('indexed', 'failed')) = (ingest_finished_at IS NOT NULL)
            ),
            -- The text is written once parsing succeeded, and kept from then on.
            CONSTRAINT ck_document_versions_text CHECK (
                (ingest_status IN ('chunking', 'embedding', 'indexed')) = (text IS NOT NULL)
            ),
            CONSTRAINT ck_document_versions_chunk_count CHECK (chunk_count >= 0),
            CONSTRAINT ck_document_versions_embedded_count
                CHECK (embedded_count BETWEEN 0 AND chunk_count),
            -- The version names a model once every passage has a vector from it.
            CONSTRAINT ck_document_versions_embedding_model CHECK (
                embedding_model IS NULL
                OR (char_length(embedding_model) BETWEEN 1 AND 200
                    AND embedded_count = chunk_count)
            ),
            CONSTRAINT ck_document_versions_change_note
                CHECK (char_length(change_note) BETWEEN 1 AND 500),
            -- Only an indexed version is published, and a published one says when and by whom.
            CONSTRAINT ck_document_versions_indexed
                CHECK (status = 'draft' OR ingest_status = 'indexed'),
            CONSTRAINT ck_document_versions_published_at
                CHECK ((status = 'draft') = (published_at IS NULL)),
            CONSTRAINT ck_document_versions_published_by
                CHECK ((published_at IS NULL) = (published_by IS NULL))
        )
        """
    )
    # One draft at a time, and one published version taking effect on any day.
    op.execute(
        "CREATE UNIQUE INDEX uq_document_versions_document_id_draft "
        "ON app.document_versions (document_id) WHERE status = 'draft'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_document_versions_document_id_effective_from_published "
        "ON app.document_versions (document_id, effective_from) WHERE status = 'published'"
    )
    op.execute(
        "CREATE INDEX ix_document_versions_document_id_status "
        "ON app.document_versions (document_id, status)"
    )
    op.execute(
        "CREATE INDEX ix_document_versions_status_effective_from "
        "ON app.document_versions (status, effective_from)"
    )
    # The nightly prune looks for files no version points to.
    op.execute("CREATE INDEX ix_document_versions_file_id ON app.document_versions (file_id)")


def create_chunks() -> None:
    """Create the passages: a version's text cut for search, with copies of the audience."""
    op.execute(
        f"""
        CREATE TABLE app.document_chunks (
            id uuid NOT NULL DEFAULT uuidv7(),
            version_id uuid NOT NULL,
            document_id uuid NOT NULL,
            ordinal smallint NOT NULL,
            section_path text[] NOT NULL DEFAULT '{{}}',
            page smallint,
            char_start integer NOT NULL,
            char_end integer NOT NULL,
            lead_chars smallint NOT NULL DEFAULT 0,
            header text NOT NULL,
            content text NOT NULL,
            token_count smallint NOT NULL,
            embedding vector(384),
            embedding_model text,
            tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english'::regconfig, header), 'A')
                || setweight(to_tsvector('english'::regconfig, content), 'B')
            ) STORED,{AUDIENCE_COLUMNS}
            published boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_document_chunks PRIMARY KEY (id),
            CONSTRAINT uq_document_chunks_version_id_ordinal UNIQUE (version_id, ordinal),
            -- A discarded draft's passages go with it.
            CONSTRAINT fk_document_chunks_version_id_document_versions
                FOREIGN KEY (version_id) REFERENCES app.document_versions (id) ON DELETE CASCADE,
            CONSTRAINT fk_document_chunks_document_id_documents
                FOREIGN KEY (document_id) REFERENCES app.documents (id),
            CONSTRAINT ck_document_chunks_ordinal CHECK (ordinal >= 0),
            CONSTRAINT ck_document_chunks_section_path
                CHECK (array_position(section_path, NULL) IS NULL),
            CONSTRAINT ck_document_chunks_page CHECK (page >= 1),
            CONSTRAINT ck_document_chunks_char_start CHECK (char_start >= 0),
            CONSTRAINT ck_document_chunks_char_end CHECK (char_end > char_start),
            -- A repeated table header starts the content without being part of the text's span.
            CONSTRAINT ck_document_chunks_lead_chars CHECK (lead_chars >= 0),
            CONSTRAINT ck_document_chunks_header CHECK (char_length(header) BETWEEN 1 AND 600),
            CONSTRAINT ck_document_chunks_content
                CHECK (char_length(content) BETWEEN 1 AND 4000),
            CONSTRAINT ck_document_chunks_token_count
                CHECK (token_count BETWEEN 1 AND {MAX_CHUNK_TOKENS}),
            CONSTRAINT ck_document_chunks_embedding_model
                CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
            {audience_checks("document_chunks")}
        )
        """
    )
    # Search orders by cosine distance under the audience and published filters on the row.
    op.execute(
        "CREATE INDEX ix_document_chunks_embedding ON app.document_chunks "
        "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
    )
    op.execute("CREATE INDEX ix_document_chunks_tsv ON app.document_chunks USING gin (tsv)")
    op.execute("CREATE INDEX ix_document_chunks_document_id ON app.document_chunks (document_id)")
    # The periodic job looks for passages still waiting for a vector.
    op.execute(
        "CREATE INDEX ix_document_chunks_version_id_pending ON app.document_chunks (version_id) "
        "WHERE embedding IS NULL"
    )


def create_version_guard() -> None:
    """Create the trigger that keeps a published version as it was read, and moves it forward."""
    new_values = ", ".join(f"NEW.{column}" for column in FINAL_VERSION_COLUMNS)
    old_values = ", ".join(f"OLD.{column}" for column in FINAL_VERSION_COLUMNS)
    op.execute(
        f"""
        CREATE FUNCTION app.document_version_guard() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
        AS $$
        BEGIN
            IF OLD.status <> 'draft' AND ({new_values}) IS DISTINCT FROM ({old_values}) THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'VR001',
                    MESSAGE = format('document version %s is final', OLD.id);
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status
                AND ((OLD.status, NEW.status) IN ({pairs(MOVES)})
                    OR (OLD.status = 'draft' AND NEW.status = 'published')) IS NOT TRUE
            THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'VR001',
                    MESSAGE = format(
                        'document version %s cannot move from %s to %s',
                        OLD.id, OLD.status, NEW.status
                    );
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER document_versions_guard BEFORE UPDATE ON app.document_versions "
        "FOR EACH ROW EXECUTE FUNCTION app.document_version_guard()"
    )


def create_chunk_guard() -> None:
    """Create the trigger that keeps what a passage says; its vector and flags may move."""
    new_values = ", ".join(f"NEW.{column}" for column in FINAL_CHUNK_COLUMNS)
    old_values = ", ".join(f"OLD.{column}" for column in FINAL_CHUNK_COLUMNS)
    op.execute(
        f"""
        CREATE FUNCTION app.document_chunk_guard() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
        AS $$
        BEGIN
            IF ({new_values}) IS DISTINCT FROM ({old_values}) THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'VR001',
                    MESSAGE = format('passage %s is final', OLD.id);
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER document_chunks_guard BEFORE UPDATE ON app.document_chunks "
        "FOR EACH ROW EXECUTE FUNCTION app.document_chunk_guard()"
    )


# The helpers below are copies of the earlier revisions': a revision is a frozen copy, so they are
# repeated here rather than imported. The SQL is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `documents_select`."""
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


def pairs(values: Sequence[tuple[str, str]]) -> str:
    """Return the pairs as a list of SQL row constructors of string literals."""
    return ", ".join(f"('{first}', '{second}')" for first, second in values)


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


def add_preferred_kinds(kinds: Sequence[str]) -> None:
    """Email new kinds to everyone who chose their email kinds, as to a new user."""
    added = f"ARRAY[{quoted(kinds)}]::text[]"
    op.execute(f"UPDATE app.notification_preferences SET email_kinds = email_kinds || {added}")  # noqa: S608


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
