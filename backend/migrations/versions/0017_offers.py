"""Offers: offer letters from templates, and the offers sent to candidates.

An offer is made on an application at the offer stage, from a template whose merge fields are
filled with the offer's terms. It is a draft until HR sends it; then its terms and its letter are
final, and the candidate's answer is recorded: accepted, or declined with a reason and perhaps a
note. A draft, a sent offer and an accepted one may be withdrawn; an accepted one keeps when it
was accepted. An application has at most one live offer (a draft, a sent one or an accepted one);
a declined or withdrawn offer makes room for another. A trigger keeps the terms of
an offer that is no longer a draft as they are and lets its status move only as described; it
raises SQLSTATE `VR001`. Inserts are not guarded.

Row-level security, one policy per cell as in the earlier revisions: offers carry pay, so only HR
and the system read and write them and their templates; admins and hiring managers never see
them. The app never deletes either: a template is deactivated, an offer withdrawn.

The revision also widens the lists these tables share with earlier revisions: the offer topics join
the outbox's topics and the kinds of notifications, emails and email preferences, and everyone who
chose their email kinds gets the new ones, as a new user would.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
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
)
NEW_TOPICS = ("offer.sent", "offer.decided")
# Each starts a job; nobody is notified of them.
INTERNAL_TOPICS = ("payroll.compute_requested", "resume.uploaded")
EARLIER_KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)
NEW_KINDS = NEW_TOPICS

EMPLOYMENT_TYPES = ("full_time", "part_time", "contract", "intern")
OFFER_STATUSES = ("draft", "sent", "accepted", "declined", "withdrawn")
# An application has at most one of these.
LIVE_STATUSES = ("draft", "sent", "accepted")
DECLINE_REASONS = (
    "compensation",
    "accepted_other_offer",
    "location",
    "role_fit",
    "start_date",
    "personal",
    "no_response",
    "other",
)
# What the candidate is offered; none of it changes once the offer is sent.
TERMS = (
    "template_id",
    "title",
    "grade",
    "department_id",
    "location_id",
    "manager_id",
    "employment_type",
    "start_date",
    "annual_ctc",
    "currency",
    "expires_on",
    "letter_md",
)
# The status moves an offer may make: a draft is sent or withdrawn; a sent offer is answered or
# withdrawn; an accepted one may still be withdrawn.
MOVES = (
    ("draft", "sent"),
    ("draft", "withdrawn"),
    ("sent", "accepted"),
    ("sent", "declined"),
    ("sent", "withdrawn"),
    ("accepted", "withdrawn"),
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


HR = role_in("hr", "system")

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.offer_templates", "SELECT", HR),
    ("app.offer_templates", "INSERT", HR),
    ("app.offer_templates", "UPDATE", HR),
    ("app.offers", "SELECT", HR),
    ("app.offers", "INSERT", HR),
    ("app.offers", "UPDATE", HR),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))


def upgrade() -> None:
    """Widen the shared lists, then create the tables, the offer guard and the policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    create_tables()
    create_offer_guard()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # A template is deactivated and an offer withdrawn; neither is deleted.
    op.execute(f"REVOKE DELETE ON {', '.join(TABLES)} FROM verve_app")


def downgrade() -> None:
    """Drop the tables and the offer guard, then narrow the lists again.

    Rows of what this revision added go with them.
    """
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION app.offer_guard()")
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def create_tables() -> None:
    """Create the offer templates and the offers."""
    op.execute(
        f"""
        CREATE TABLE app.offer_templates (
            id uuid NOT NULL DEFAULT uuidv7(),
            name text NOT NULL,
            employment_type text,
            body_md text NOT NULL,
            active boolean NOT NULL DEFAULT true,{ENTITY_COLUMNS},
            CONSTRAINT pk_offer_templates PRIMARY KEY (id),
            CONSTRAINT uq_offer_templates_name UNIQUE (name),
            CONSTRAINT ck_offer_templates_name CHECK (char_length(name) BETWEEN 3 AND 80),
            -- NULL: a template for any type of employment.
            CONSTRAINT ck_offer_templates_employment_type
                CHECK (employment_type IN ({quoted(EMPLOYMENT_TYPES)})),
            CONSTRAINT ck_offer_templates_body_md CHECK (char_length(body_md) BETWEEN 1 AND 20000)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.offers (
            id uuid NOT NULL DEFAULT uuidv7(),
            application_id uuid NOT NULL,
            requisition_id uuid NOT NULL,
            template_id uuid NOT NULL,
            status text NOT NULL,
            title text NOT NULL,
            grade text NOT NULL,
            department_id uuid NOT NULL,
            location_id uuid NOT NULL,
            manager_id uuid,
            employment_type text NOT NULL,
            start_date date NOT NULL,
            annual_ctc numeric(12, 2) NOT NULL,
            currency char(3) NOT NULL DEFAULT 'INR',
            expires_on date NOT NULL,
            letter_md text NOT NULL,
            sent_at timestamptz,
            sent_by uuid,
            decided_at timestamptz,
            decided_by uuid,
            decline_reason text,
            decline_note text,
            withdraw_reason text,
            created_by uuid NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_offers PRIMARY KEY (id),
            CONSTRAINT fk_offers_application_id_requisition_id_applications
                FOREIGN KEY (application_id, requisition_id)
                REFERENCES app.applications (id, requisition_id),
            CONSTRAINT fk_offers_template_id_offer_templates
                FOREIGN KEY (template_id) REFERENCES app.offer_templates (id),
            CONSTRAINT fk_offers_department_id_departments
                FOREIGN KEY (department_id) REFERENCES app.departments (id),
            CONSTRAINT fk_offers_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id),
            CONSTRAINT fk_offers_manager_id_employees
                FOREIGN KEY (manager_id) REFERENCES app.employees (id),
            CONSTRAINT fk_offers_sent_by_users FOREIGN KEY (sent_by) REFERENCES app.users (id),
            CONSTRAINT fk_offers_decided_by_users
                FOREIGN KEY (decided_by) REFERENCES app.users (id),
            CONSTRAINT fk_offers_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT ck_offers_status CHECK (status IN ({quoted(OFFER_STATUSES)})),
            CONSTRAINT ck_offers_title CHECK (char_length(title) BETWEEN 1 AND 120),
            CONSTRAINT ck_offers_grade CHECK (char_length(grade) BETWEEN 1 AND 20),
            CONSTRAINT ck_offers_employment_type
                CHECK (employment_type IN ({quoted(EMPLOYMENT_TYPES)})),
            CONSTRAINT ck_offers_annual_ctc CHECK (annual_ctc > 0),
            CONSTRAINT ck_offers_currency CHECK (currency = 'INR'),
            CONSTRAINT ck_offers_letter_md CHECK (char_length(letter_md) BETWEEN 1 AND 30000),
            -- The candidate answers by the start date at the latest.
            CONSTRAINT ck_offers_expires_on CHECK (expires_on <= start_date),
            -- Only a draft was never sent, but a draft may be withdrawn unsent.
            CONSTRAINT ck_offers_sent_at
                CHECK (((status = 'draft') = (sent_at IS NULL)) OR status = 'withdrawn'),
            -- The candidate's answer has a time, and only an answer; an accepted offer that is
            -- withdrawn keeps it.
            CONSTRAINT ck_offers_decided_at CHECK (
                ((status IN ('accepted', 'declined')) = (decided_at IS NOT NULL))
                OR status = 'withdrawn'
            ),
            CONSTRAINT ck_offers_declined
                CHECK ((status = 'declined') = (decline_reason IS NOT NULL)),
            CONSTRAINT ck_offers_decline_reason
                CHECK (decline_reason IN ({quoted(DECLINE_REASONS)})),
            -- What the candidate said when declining, only on a declined offer.
            CONSTRAINT ck_offers_decline_note CHECK (decline_note IS NULL OR status = 'declined'),
            CONSTRAINT ck_offers_decline_note_length CHECK (char_length(decline_note) <= 500),
            CONSTRAINT ck_offers_withdrawn
                CHECK ((status = 'withdrawn') = (withdraw_reason IS NOT NULL)),
            CONSTRAINT ck_offers_withdraw_reason CHECK (char_length(withdraw_reason) <= 500)
        )
        """
    )
    # One live offer per application: a declined or withdrawn one makes room for the next.
    op.execute(
        "CREATE UNIQUE INDEX uq_offers_application_id_live ON app.offers (application_id) "
        f"WHERE status IN ({quoted(LIVE_STATUSES)})"
    )
    op.execute("CREATE INDEX ix_offers_status ON app.offers (status)")


def create_offer_guard() -> None:
    """Create the trigger that keeps a sent offer's terms, and lets its status move as allowed."""
    new_terms = ", ".join(f"NEW.{column}" for column in TERMS)
    old_terms = ", ".join(f"OLD.{column}" for column in TERMS)
    op.execute(
        f"""
        CREATE FUNCTION app.offer_guard() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
        AS $$
        BEGIN
            IF OLD.status <> 'draft' AND ({new_terms}) IS DISTINCT FROM ({old_terms}) THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'VR001',
                    MESSAGE = format('offer %s is no longer a draft; its terms are final', OLD.id);
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status
                AND ((OLD.status, NEW.status) IN ({pairs(MOVES)})) IS NOT TRUE
            THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'VR001',
                    MESSAGE = format(
                        'offer %s cannot move from %s to %s', OLD.id, OLD.status, NEW.status
                    );
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER offers_guard BEFORE UPDATE ON app.offers "
        "FOR EACH ROW EXECUTE FUNCTION app.offer_guard()"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `offers_select`."""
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
