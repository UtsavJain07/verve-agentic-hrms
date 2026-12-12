"""Performance: the grade ladder, review cycles, goals and key results, reviews and the 9-box.

`app.grades` is the ladder: every grade has a rank, and a move between two ranked grades is a
promotion or a demotion. A review cycle covers half a year (H1 or H2) and goes from draft to
active, when all of its reviews are created at once, and then to closed. A goal's key results each
move from a start value towards a target; progress is worked out when read and never stored. A
review starts with the reviewee's own assessment, then the reviewer's; CHECKs tie its fields to its
status. A 9-box placement puts someone at a performance and a potential, 1 to 3 each, in a cycle.

Row-level security, one policy per cell as in the earlier revisions:
- everyone signed in reads the ladder and the cycles; HR and admins keep the ladder, HR the cycles;
- goals and their key results: the owner, their managers up the line, HR and admins read them;
  the owner, those managers and HR write them;
- reviews: the reviewee, the reviewer, managers up the line, HR and admins read them; only the
  system writes them, after the service has checked who may act;
- placements: managers for their reporting subtree, HR and admins for everyone, and nobody sees or
  writes their own.
The app never deletes any of these rows: a goal is dropped, not deleted.

The revision also widens the lists these tables share with earlier revisions: the review topics
join the outbox's and the kinds of notifications, emails and email preferences, and everyone who
chose their email kinds gets the new ones, as a new user would; and a job change may be a demotion.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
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
)
NEW_TOPICS = (
    "review.self_submitted",
    "review.completed",
)
# Starts the compute job; nobody is notified of it.
INTERNAL_TOPICS = ("payroll.compute_requested",)
EARLIER_KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)
NEW_KINDS = NEW_TOPICS
EARLIER_REASONS = ("join", "transfer", "promotion", "exit")
REASONS = ("join", "transfer", "promotion", "demotion", "exit")

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


def in_my_subtree(column: str) -> str:
    """Return the condition "`column` is someone below me in the reporting hierarchy"."""
    below_me = f"rc.ancestor_id = {ME} AND rc.descendant_id = {column} AND rc.depth > 0"
    # Built only from this module's constants; nothing here comes from input.
    return f"EXISTS (SELECT 1 FROM app.reporting_closure rc WHERE {below_me})"  # noqa: S608


SYSTEM = role_in("system")
HR = role_in("hr", "system")
PEOPLE_ADMINS = role_in("hr", "admin", "system")
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"
SELF_SUBTREE_OR_PEOPLE_ADMINS = (
    f"employee_id = {ME} OR {in_my_subtree('employee_id')} OR {PEOPLE_ADMINS}"
)
# The owner, their managers up the line, and HR write goals; admins only read other people's.
GOAL_WRITERS = f"employee_id = {ME} OR {in_my_subtree('employee_id')} OR {HR}"
# A key result follows its goal; the subquery sees only the goals the caller may see.
VISIBLE_GOAL = "EXISTS (SELECT 1 FROM app.goals g WHERE g.id = key_results.goal_id)"
WRITABLE_GOAL = (
    "EXISTS (SELECT 1 FROM app.goals g WHERE g.id = key_results.goal_id "  # noqa: S608
    f"AND (g.employee_id = {ME} OR {in_my_subtree('g.employee_id')} OR {HR}))"
)
REVIEW_READERS = (
    f"employee_id = {ME} OR reviewer_id = {ME} OR {in_my_subtree('employee_id')} OR {PEOPLE_ADMINS}"
)
# Calibration is for managers and HR: nobody sees or places themselves.
NOT_ME = f"employee_id IS DISTINCT FROM {ME}"
PLACEMENT_READERS = f"({in_my_subtree('employee_id')} OR {PEOPLE_ADMINS}) AND {NOT_ME}"
PLACEMENT_WRITERS = f"({in_my_subtree('employee_id')} OR {HR}) AND {NOT_ME}"
# HR and admins read the whole audit log, which records every placement with its values. A
# restrictive policy hides the placements about the reader there too; the system sees them all
# (the tamper check reads the chain as the system).
NOT_MY_PLACEMENT_EVENT = (
    "entity_type IS DISTINCT FROM 'ninebox_placement' "
    f"OR coalesce(after ->> 'employee_id', before ->> 'employee_id') IS DISTINCT FROM {ME}::text "
    f"OR {SYSTEM}"
)
AUDIT_PLACEMENT_POLICY = "audit_log_select_not_my_placement"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.grades", "SELECT", SIGNED_IN),
    ("app.grades", "INSERT", PEOPLE_ADMINS),
    ("app.grades", "UPDATE", PEOPLE_ADMINS),
    ("app.review_cycles", "SELECT", SIGNED_IN),
    ("app.review_cycles", "INSERT", HR),
    ("app.review_cycles", "UPDATE", HR),
    ("app.goals", "SELECT", SELF_SUBTREE_OR_PEOPLE_ADMINS),
    ("app.goals", "INSERT", GOAL_WRITERS),
    ("app.goals", "UPDATE", GOAL_WRITERS),
    ("app.key_results", "SELECT", VISIBLE_GOAL),
    ("app.key_results", "INSERT", WRITABLE_GOAL),
    ("app.key_results", "UPDATE", WRITABLE_GOAL),
    ("app.reviews", "SELECT", REVIEW_READERS),
    ("app.reviews", "INSERT", SYSTEM),
    ("app.reviews", "UPDATE", SYSTEM),
    ("app.ninebox_placements", "SELECT", PLACEMENT_READERS),
    ("app.ninebox_placements", "INSERT", PLACEMENT_WRITERS),
    ("app.ninebox_placements", "UPDATE", PLACEMENT_WRITERS),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))


def upgrade() -> None:
    """Widen the shared lists, then create the tables and their policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    set_check("app.job_history", "ck_job_history_reason", f"reason IN ({quoted(REASONS)})")
    create_ladder_and_cycles()
    create_goals()
    create_reviews_and_placements()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # Nothing here is deleted by the app: grades and cycles stay for history, goals are dropped.
    op.execute(f"REVOKE DELETE ON {', '.join(TABLES)} FROM verve_app")
    op.execute(
        f"CREATE POLICY {AUDIT_PLACEMENT_POLICY} ON audit.audit_log AS RESTRICTIVE "
        f"FOR SELECT TO verve_app USING ({NOT_MY_PLACEMENT_EVENT})"
    )


def downgrade() -> None:
    """Drop the tables, then narrow the lists; rows of what this revision added go with them."""
    op.execute(f"DROP POLICY {AUDIT_PLACEMENT_POLICY} ON audit.audit_log")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    # Before grades had ranks, a move down a grade was a transfer; the history keeps its rows.
    op.execute("UPDATE app.job_history SET reason = 'transfer' WHERE reason = 'demotion'")
    set_check("app.job_history", "ck_job_history_reason", f"reason IN ({quoted(EARLIER_REASONS)})")
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def create_ladder_and_cycles() -> None:
    """Create the grade ladder and the review cycles."""
    op.execute(
        """
        CREATE TABLE app.grades (
            code text NOT NULL,
            rank smallint NOT NULL,
            name text NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_grades PRIMARY KEY (code),
            CONSTRAINT uq_grades_rank UNIQUE (rank),
            CONSTRAINT ck_grades_code CHECK (code ~ '^[A-Z0-9][A-Z0-9-]{0,9}$'),
            CONSTRAINT ck_grades_rank CHECK (rank > 0)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.review_cycles (
            id uuid NOT NULL DEFAULT uuidv7(),
            name text NOT NULL,
            kind text NOT NULL,
            year smallint NOT NULL,
            starts_on date NOT NULL,
            ends_on date NOT NULL,
            self_due date NOT NULL,
            manager_due date NOT NULL,
            status text NOT NULL,
            activated_at timestamptz,
            closed_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_review_cycles PRIMARY KEY (id),
            CONSTRAINT uq_review_cycles_year_kind UNIQUE (year, kind),
            CONSTRAINT ck_review_cycles_kind CHECK (kind IN ('h1', 'h2')),
            CONSTRAINT ck_review_cycles_status CHECK (status IN ('draft', 'active', 'closed')),
            CONSTRAINT ck_review_cycles_dates CHECK (
                starts_on < ends_on AND starts_on <= self_due AND self_due <= manager_due
            ),
            -- A cycle was activated unless it is a draft, and closed only when it is closed.
            CONSTRAINT ck_review_cycles_activated_at
                CHECK ((status = 'draft') = (activated_at IS NULL)),
            CONSTRAINT ck_review_cycles_closed_at
                CHECK ((status = 'closed') = (closed_at IS NOT NULL))
        )
        """
    )


def create_goals() -> None:
    """Create goals and their key results."""
    op.execute(
        f"""
        CREATE TABLE app.goals (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            cycle_id uuid,
            title text NOT NULL,
            description text,
            status text NOT NULL,
            due_on date,
            created_by uuid NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_goals PRIMARY KEY (id),
            CONSTRAINT fk_goals_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_goals_cycle_id_review_cycles
                FOREIGN KEY (cycle_id) REFERENCES app.review_cycles (id),
            CONSTRAINT fk_goals_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT ck_goals_status CHECK (status IN ('active', 'done', 'dropped')),
            CONSTRAINT ck_goals_title CHECK (char_length(title) BETWEEN 3 AND 140),
            CONSTRAINT ck_goals_description CHECK (char_length(description) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX ix_goals_employee_id_cycle_id ON app.goals (employee_id, cycle_id)")
    op.execute(
        f"""
        CREATE TABLE app.key_results (
            id uuid NOT NULL DEFAULT uuidv7(),
            goal_id uuid NOT NULL,
            title text NOT NULL,
            start_value numeric(14, 2) NOT NULL,
            target_value numeric(14, 2) NOT NULL,
            current_value numeric(14, 2) NOT NULL,
            unit text,
            sort_order smallint NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_key_results PRIMARY KEY (id),
            CONSTRAINT fk_key_results_goal_id_goals
                FOREIGN KEY (goal_id) REFERENCES app.goals (id),
            -- Progress divides by the distance from start to target.
            CONSTRAINT ck_key_results_target_value CHECK (target_value <> start_value),
            CONSTRAINT ck_key_results_title CHECK (char_length(title) BETWEEN 3 AND 140),
            CONSTRAINT ck_key_results_unit CHECK (char_length(unit) <= 16),
            CONSTRAINT ck_key_results_sort_order CHECK (sort_order >= 0)
        )
        """
    )
    op.execute("CREATE INDEX ix_key_results_goal_id ON app.key_results (goal_id)")


def create_reviews_and_placements() -> None:
    """Create reviews and 9-box placements."""
    op.execute(
        f"""
        CREATE TABLE app.reviews (
            id uuid NOT NULL DEFAULT uuidv7(),
            cycle_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            reviewer_id uuid,
            status text NOT NULL,
            self_rating smallint,
            self_text text,
            self_submitted_at timestamptz,
            manager_rating smallint,
            manager_text text,
            manager_submitted_at timestamptz,
            completed_by uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_reviews PRIMARY KEY (id),
            CONSTRAINT uq_reviews_cycle_id_employee_id UNIQUE (cycle_id, employee_id),
            CONSTRAINT fk_reviews_cycle_id_review_cycles
                FOREIGN KEY (cycle_id) REFERENCES app.review_cycles (id),
            CONSTRAINT fk_reviews_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_reviews_reviewer_id_employees
                FOREIGN KEY (reviewer_id) REFERENCES app.employees (id),
            CONSTRAINT fk_reviews_completed_by_users
                FOREIGN KEY (completed_by) REFERENCES app.users (id),
            CONSTRAINT ck_reviews_status
                CHECK (status IN ('self_pending', 'manager_pending', 'completed')),
            CONSTRAINT ck_reviews_self_rating CHECK (self_rating BETWEEN 1 AND 5),
            CONSTRAINT ck_reviews_manager_rating CHECK (manager_rating BETWEEN 1 AND 5),
            CONSTRAINT ck_reviews_not_own_reviewer CHECK (reviewer_id <> employee_id),
            -- The self review is there from manager_pending on, and only then.
            CONSTRAINT ck_reviews_self_fields CHECK (
                (status = 'self_pending') = (self_rating IS NULL)
                AND (self_rating IS NULL) = (self_text IS NULL)
                AND (self_rating IS NULL) = (self_submitted_at IS NULL)
            ),
            -- The manager's review, and who completed it, exist only once it is completed.
            CONSTRAINT ck_reviews_manager_fields CHECK (
                (status = 'completed') = (manager_rating IS NOT NULL)
                AND (manager_rating IS NULL) = (manager_text IS NULL)
                AND (manager_rating IS NULL) = (manager_submitted_at IS NULL)
                AND (manager_rating IS NULL) = (completed_by IS NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX ix_reviews_reviewer_id_status ON app.reviews (reviewer_id, status)")
    op.execute(
        f"""
        CREATE TABLE app.ninebox_placements (
            id uuid NOT NULL DEFAULT uuidv7(),
            cycle_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            performance smallint NOT NULL,
            potential smallint NOT NULL,
            note text,
            placed_by uuid NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_ninebox_placements PRIMARY KEY (id),
            CONSTRAINT uq_ninebox_placements_cycle_id_employee_id UNIQUE (cycle_id, employee_id),
            CONSTRAINT fk_ninebox_placements_cycle_id_review_cycles
                FOREIGN KEY (cycle_id) REFERENCES app.review_cycles (id),
            CONSTRAINT fk_ninebox_placements_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_ninebox_placements_placed_by_users
                FOREIGN KEY (placed_by) REFERENCES app.users (id),
            CONSTRAINT ck_ninebox_placements_performance CHECK (performance BETWEEN 1 AND 3),
            CONSTRAINT ck_ninebox_placements_potential CHECK (potential BETWEEN 1 AND 3),
            CONSTRAINT ck_ninebox_placements_note CHECK (char_length(note) <= 280)
        )
        """
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `goals_select`."""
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
