"""Jobs and events: the job queue, the transactional outbox, notifications and the email outbox.

The job queue is procrastinate's own schema, read from the installed package (its version is
pinned) and created inside the `procrastinate` schema: its SQL names nothing explicitly, so the
search path decides where everything goes. Its functions also look tables up through the search
path when they run, which for the app role includes `procrastinate`.

`app.domain_events` is the transactional outbox: a service writes an event in the same
transaction as the change it describes, so an event exists exactly when its change committed. A
statement trigger wakes the relay with `NOTIFY verve_outbox`; the notification carries no data,
it only says "look at the outbox now".

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import context, op
from procrastinate.schema import SchemaManager

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# Every event topic, which is also the kind of the notifications and emails it leads to.
TOPICS = (
    "leave.requested",
    "leave.decided",
    "leave.cancelled",
    "leave.withdrawn",
    "regularisation.requested",
    "regularisation.decided",
    "approval.reminder",
    "employee.exited",
)
TOPIC_LIST = ", ".join(f"'{topic}'" for topic in TOPICS)

NOTIFY_OUTBOX = """
CREATE FUNCTION app.notify_outbox() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog
AS $$
BEGIN
    PERFORM pg_notify('verve_outbox', '');
    RETURN NULL;
END
$$
"""


def upgrade() -> None:
    """Create the job queue's schema, the outbox and the notification tables."""
    create_job_queue()
    create_outbox()
    create_notifications()


def create_job_queue() -> None:
    """Apply procrastinate's schema inside `procrastinate` and grant the app role its use."""
    execute_as_written("SET LOCAL search_path = procrastinate;")
    execute_as_written(SchemaManager.get_schema())
    # Back to the session's search path; no earlier migration changes it.
    execute_as_written("SET LOCAL search_path TO DEFAULT;")
    # The default privileges of the schema already cover tables and sequences; the grants are
    # spelled out so the job queue's needs are visible in one place.
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA procrastinate TO verve_app"
    )
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA procrastinate TO verve_app")
    op.execute("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA procrastinate TO verve_app")


def execute_as_written(sql: str) -> None:
    """Run SQL exactly as written: several statements at once, no parameters, `%` kept as is.

    Offline (`--sql`), the SQL is printed as it is.
    """
    if context.is_offline_mode():
        op.get_context().impl.static_output(sql.strip())
    else:
        # Without parameters the driver sends the text untouched, in one round trip.
        op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})


def create_outbox() -> None:
    """Create `app.domain_events` and the trigger that wakes the relay."""
    op.execute(
        f"""
        CREATE TABLE app.domain_events (
            id uuid NOT NULL DEFAULT uuidv7(),
            topic text NOT NULL,
            aggregate_type text NOT NULL,
            aggregate_id uuid NOT NULL,
            payload jsonb NOT NULL,
            occurred_at timestamptz NOT NULL,
            published_at timestamptz,
            attempts integer NOT NULL DEFAULT 0,
            last_error text,
            CONSTRAINT pk_domain_events PRIMARY KEY (id),
            CONSTRAINT ck_domain_events_topic CHECK (topic IN ({TOPIC_LIST})),
            CONSTRAINT ck_domain_events_attempts CHECK (attempts >= 0)
        )
        """
    )
    # The relay reads unpublished events in id order (UUIDv7: the order they were written).
    op.execute(
        "CREATE INDEX ix_domain_events_unpublished ON app.domain_events (id) "
        "WHERE published_at IS NULL"
    )
    # Pruning removes events published more than a week ago.
    op.execute(
        "CREATE INDEX ix_domain_events_published_at ON app.domain_events (published_at) "
        "WHERE published_at IS NOT NULL"
    )
    op.execute(NOTIFY_OUTBOX)
    op.execute(
        "CREATE TRIGGER domain_events_notify AFTER INSERT ON app.domain_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION app.notify_outbox()"
    )


def create_notifications() -> None:
    """Create in-app notifications, email preferences and the mock email outbox."""
    op.execute(
        f"""
        CREATE TABLE app.notifications (
            id uuid NOT NULL DEFAULT uuidv7(),
            user_id uuid NOT NULL,
            kind text NOT NULL,
            title text NOT NULL,
            body text NOT NULL,
            link text,
            event_id uuid,
            read_at timestamptz,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_notifications PRIMARY KEY (id),
            -- A consumer that runs twice for one event adds nothing the second time.
            CONSTRAINT uq_notifications_event_id_user_id UNIQUE (event_id, user_id),
            CONSTRAINT fk_notifications_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_notifications_kind CHECK (kind IN ({TOPIC_LIST}))
        )
        """
    )
    op.execute("CREATE INDEX ix_notifications_user_id_id ON app.notifications (user_id, id)")
    op.execute(
        "CREATE INDEX ix_notifications_unread ON app.notifications (user_id) WHERE read_at IS NULL"
    )
    op.execute(
        f"""
        CREATE TABLE app.notification_preferences (
            user_id uuid NOT NULL,
            email_kinds text[] NOT NULL DEFAULT ARRAY[{TOPIC_LIST}]::text[],{ENTITY_COLUMNS},
            CONSTRAINT pk_notification_preferences PRIMARY KEY (user_id),
            CONSTRAINT fk_notification_preferences_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_notification_preferences_email_kinds
                CHECK (email_kinds <@ ARRAY[{TOPIC_LIST}]::text[])
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.email_outbox (
            id uuid NOT NULL DEFAULT uuidv7(),
            to_address text NOT NULL,
            subject text NOT NULL,
            body_text text NOT NULL,
            kind text NOT NULL,
            event_id uuid,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_email_outbox PRIMARY KEY (id),
            CONSTRAINT uq_email_outbox_event_id_to_address UNIQUE (event_id, to_address),
            CONSTRAINT ck_email_outbox_kind CHECK (kind IN ({TOPIC_LIST}))
        )
        """
    )


def downgrade() -> None:
    """Drop the notification tables, the outbox and the job queue's objects."""
    op.execute("DROP TABLE app.email_outbox")
    op.execute("DROP TABLE app.notification_preferences")
    op.execute("DROP TABLE app.notifications")
    op.execute("DROP TRIGGER domain_events_notify ON app.domain_events")
    op.execute("DROP FUNCTION app.notify_outbox()")
    op.execute("DROP TABLE app.domain_events")
    # The schema holds nothing but the job queue, so it is recreated empty, as the first
    # migration left it, with the same default privileges.
    op.execute("DROP SCHEMA procrastinate CASCADE")
    op.execute("CREATE SCHEMA procrastinate AUTHORIZATION verve_owner")
    op.execute("GRANT USAGE ON SCHEMA procrastinate TO verve_app")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE verve_owner IN SCHEMA procrastinate "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO verve_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE verve_owner IN SCHEMA procrastinate "
        "GRANT USAGE, SELECT ON SEQUENCES TO verve_app"
    )
