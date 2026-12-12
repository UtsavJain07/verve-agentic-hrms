"""Announcements: posts for an audience, the pinned post, and reactions.

A post is written as a draft, then published at once or scheduled; a job publishes scheduled
posts when they are due. Its audience is everyone, or a list of departments or of offices (their
ids in `audience_ids`, empty for everyone). At most one published post is pinned: a partial unique
index is the guard, and pinning another post unpins the old one in the same transaction. A post
is archived when it is no longer current; only drafts are ever deleted.

Row-level security, one policy per cell as in the earlier revisions: HR and admins see and write
every post, and its author sees it; everyone else who is signed in sees a post once it is
published and only if they are in its audience. A reaction is private to the person who reacted:
each person sees, adds and removes only their own, and only on a published post they can see.
Counts are made by the system, so no one reads who else reacted. A reaction never changes; it is
added or removed.

The revision also adds `announcement.published` to the outbox's topics and to the kinds of
notifications, emails and email preferences, and everyone who chose their email kinds gets it, as
a new user would.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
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
)
NEW_TOPICS = ("announcement.published",)
# Starts the compute job; nobody is notified of it.
INTERNAL_TOPICS = ("payroll.compute_requested",)
EARLIER_KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)
NEW_KINDS = NEW_TOPICS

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
WRITERS = role_in("hr", "admin", "system")
# The signed-in person works in one of the post's departments or offices.
IN_AUDIENCE = (
    "announcements.audience = 'everyone' OR EXISTS (SELECT 1 FROM app.employees e "  # noqa: S608
    f"WHERE e.id = {ME} AND ("
    "(announcements.audience = 'departments' "
    "AND e.department_id = ANY (announcements.audience_ids)) "
    "OR (announcements.audience = 'locations' "
    "AND e.location_id = ANY (announcements.audience_ids))))"
)
# A published post is for signed-in people only: without a context every helper is NULL, and
# a post for everyone would otherwise be readable by any connection.
READERS = (
    f"author_id = {UID} OR {WRITERS} "
    f"OR ({UID} IS NOT NULL AND status = 'published' AND ({IN_AUDIENCE}))"
)
# The subquery sees only the posts the caller may see.
VISIBLE_PUBLISHED_POST = (
    "EXISTS (SELECT 1 FROM app.announcements a "
    "WHERE a.id = announcement_reactions.announcement_id AND a.status = 'published')"
)

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.announcements", "SELECT", READERS),
    ("app.announcements", "INSERT", WRITERS),
    ("app.announcements", "UPDATE", WRITERS),
    # Published posts are archived, never deleted.
    ("app.announcements", "DELETE", f"{role_in('hr', 'admin')} AND status = 'draft'"),
    ("app.announcement_reactions", "SELECT", f"user_id = {UID} OR {SYSTEM}"),
    ("app.announcement_reactions", "INSERT", f"user_id = {UID} AND {VISIBLE_PUBLISHED_POST}"),
    ("app.announcement_reactions", "DELETE", f"user_id = {UID}"),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))


def upgrade() -> None:
    """Widen the topics and the notification kinds, then create the tables and their policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    create_tables()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE ON app.announcement_reactions FROM verve_app")


def downgrade() -> None:
    """Drop the tables, then narrow the lists; rows of what this revision added go with them."""
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def create_tables() -> None:
    """Create the posts and their reactions."""
    op.execute(
        """
        CREATE TABLE app.announcements (
            id uuid NOT NULL DEFAULT uuidv7(),
            title text NOT NULL,
            body_md text NOT NULL,
            priority text NOT NULL,
            pinned boolean NOT NULL DEFAULT false,
            audience text NOT NULL,
            audience_ids uuid[] NOT NULL DEFAULT '{}',
            status text NOT NULL,
            publish_at timestamptz,
            published_at timestamptz,
            notified_at timestamptz,
            author_id uuid NOT NULL,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL,
            CONSTRAINT pk_announcements PRIMARY KEY (id),
            CONSTRAINT fk_announcements_author_id_users
                FOREIGN KEY (author_id) REFERENCES app.users (id),
            CONSTRAINT ck_announcements_title CHECK (char_length(title) BETWEEN 3 AND 140),
            CONSTRAINT ck_announcements_body_md CHECK (char_length(body_md) BETWEEN 1 AND 20000),
            CONSTRAINT ck_announcements_priority CHECK (priority IN ('normal', 'important')),
            CONSTRAINT ck_announcements_audience
                CHECK (audience IN ('everyone', 'departments', 'locations')),
            CONSTRAINT ck_announcements_status
                CHECK (status IN ('draft', 'scheduled', 'published', 'archived')),
            -- Everyone, or at least one department or office.
            CONSTRAINT ck_announcements_audience_ids
                CHECK ((audience = 'everyone') = (cardinality(audience_ids) = 0)),
            CONSTRAINT ck_announcements_publish_at
                CHECK (status <> 'scheduled' OR publish_at IS NOT NULL),
            CONSTRAINT ck_announcements_published_at
                CHECK (status <> 'published' OR published_at IS NOT NULL),
            -- A scheduled post may carry the pin it takes when it is published.
            CONSTRAINT ck_announcements_pinned
                CHECK (NOT pinned OR status IN ('scheduled', 'published'))
        )
        """
    )
    # One pinned post at a time.
    op.execute(
        "CREATE UNIQUE INDEX uq_announcements_pinned_published ON app.announcements (pinned) "
        "WHERE pinned AND status = 'published'"
    )
    # The feed: published posts, newest first.
    op.execute(
        "CREATE INDEX ix_announcements_status_published_at "
        "ON app.announcements (status, published_at DESC)"
    )
    op.execute(
        """
        CREATE TABLE app.announcement_reactions (
            announcement_id uuid NOT NULL,
            user_id uuid NOT NULL,
            kind text NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_announcement_reactions PRIMARY KEY (announcement_id, user_id, kind),
            CONSTRAINT fk_announcement_reactions_announcement_id_announcements
                FOREIGN KEY (announcement_id) REFERENCES app.announcements (id),
            CONSTRAINT fk_announcement_reactions_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_announcement_reactions_kind
                CHECK (kind IN ('thumbs_up', 'heart', 'party', 'clap', 'bulb'))
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `announcements_select`."""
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
