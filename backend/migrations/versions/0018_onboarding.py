"""Onboarding: checklist templates, and the checklists of people who join or leave.

A template lists the tasks for people who join (onboarding) or leave (offboarding): for the whole
company, a department, an employment type, or a department and a type. There is at most one
template for each kind, department and type, an empty department or type counting as a value of
its own. Each task has an owner role (HR, IT, the manager or the person), a due date given in
days from the anchor date, and may be one the system completes itself (turning a leaver's sign-in
off, which IT owns). A checklist copies the tasks of the matching templates when someone joins
(anchored on the join date) or leaves (anchored on the last working day), so a later change to a
template changes no checklist; a person has at most one active checklist of each kind.

Row-level security, one policy per cell as in the earlier revisions:
- templates and their tasks: HR and admins read and write them; a template is deactivated, never
  deleted, while a task may be removed from it;
- checklists: the person, their managers up the line, HR and admins read them; HR, admins and
  the system create them and keep their status; none is ever deleted;
- a checklist's tasks: whoever may read the checklist reads them; HR, admins and the system add
  them; a task's assignee, HR, admins and the system change it, and the service decides who else
  acts for a group (HR, or the admins for IT); none is ever deleted.

The revision also widens the lists these tables share with earlier revisions: the hire and
checklist topics join the outbox's topics and the kinds of notifications, emails and email
preferences, and everyone who chose their email kinds gets the new ones, as a new user would.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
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
)
NEW_TOPICS = ("application.hired", "checklist.created", "checklist.task_overdue")
# Each starts a job; nobody is notified of them.
INTERNAL_TOPICS = ("payroll.compute_requested", "resume.uploaded")
EARLIER_KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)
NEW_KINDS = NEW_TOPICS

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""
OWNER_ROLES = "('hr', 'it', 'manager', 'employee')"

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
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


PEOPLE_ADMINS = role_in("hr", "admin", "system")
CHECKLIST_READERS = (
    f"employee_id = {ME} OR {in_my_subtree('checklists.employee_id')} OR {PEOPLE_ADMINS}"
)
# A task follows its checklist; the subquery sees only the checklists the caller may see.
VISIBLE_CHECKLIST = (
    "EXISTS (SELECT 1 FROM app.checklists c WHERE c.id = checklist_tasks.checklist_id)"
)
TASK_WRITERS = f"assignee_id = {ME} OR {PEOPLE_ADMINS}"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.checklist_templates", "SELECT", PEOPLE_ADMINS),
    ("app.checklist_templates", "INSERT", PEOPLE_ADMINS),
    ("app.checklist_templates", "UPDATE", PEOPLE_ADMINS),
    ("app.checklist_template_tasks", "SELECT", PEOPLE_ADMINS),
    ("app.checklist_template_tasks", "INSERT", PEOPLE_ADMINS),
    ("app.checklist_template_tasks", "UPDATE", PEOPLE_ADMINS),
    ("app.checklist_template_tasks", "DELETE", PEOPLE_ADMINS),
    ("app.checklists", "SELECT", CHECKLIST_READERS),
    ("app.checklists", "INSERT", PEOPLE_ADMINS),
    ("app.checklists", "UPDATE", PEOPLE_ADMINS),
    ("app.checklist_tasks", "SELECT", VISIBLE_CHECKLIST),
    ("app.checklist_tasks", "INSERT", PEOPLE_ADMINS),
    ("app.checklist_tasks", "UPDATE", TASK_WRITERS),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))
# Templates are deactivated, and checklists and their tasks kept for history: never deleted.
UNDELETABLE = ("app.checklist_templates", "app.checklists", "app.checklist_tasks")


def upgrade() -> None:
    """Widen the topics and the notification kinds, then create the tables and their policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    create_templates()
    create_checklists()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute(f"REVOKE DELETE ON {', '.join(UNDELETABLE)} FROM verve_app")


def downgrade() -> None:
    """Drop the tables, then narrow the lists; rows of what this revision added go with them."""
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def create_templates() -> None:
    """Create the checklist templates and their tasks."""
    op.execute(
        f"""
        CREATE TABLE app.checklist_templates (
            id uuid NOT NULL DEFAULT uuidv7(),
            kind text NOT NULL,
            name text NOT NULL,
            department_id uuid,
            employment_type text,
            active boolean NOT NULL DEFAULT true,{ENTITY_COLUMNS},
            CONSTRAINT pk_checklist_templates PRIMARY KEY (id),
            -- One template per kind, department and type; "every department" or "every type"
            -- (NULL) takes its slot like any other value.
            CONSTRAINT uq_checklist_templates_kind_department_id_employment_type
                UNIQUE NULLS NOT DISTINCT (kind, department_id, employment_type),
            CONSTRAINT fk_checklist_templates_department_id_departments
                FOREIGN KEY (department_id) REFERENCES app.departments (id),
            CONSTRAINT ck_checklist_templates_kind CHECK (kind IN ('onboarding', 'offboarding')),
            CONSTRAINT ck_checklist_templates_name CHECK (char_length(name) BETWEEN 3 AND 80),
            CONSTRAINT ck_checklist_templates_employment_type
                CHECK (employment_type IN ('full_time', 'part_time', 'contract', 'intern'))
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.checklist_template_tasks (
            id uuid NOT NULL DEFAULT uuidv7(),
            template_id uuid NOT NULL,
            title text NOT NULL,
            description text,
            owner_role text NOT NULL,
            due_offset_days smallint NOT NULL,
            action text,
            sort_order smallint NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_checklist_template_tasks PRIMARY KEY (id),
            CONSTRAINT fk_checklist_template_tasks_template_id_checklist_templates
                FOREIGN KEY (template_id) REFERENCES app.checklist_templates (id),
            CONSTRAINT ck_checklist_template_tasks_title
                CHECK (char_length(title) BETWEEN 3 AND 120),
            CONSTRAINT ck_checklist_template_tasks_description
                CHECK (char_length(description) <= 1000),
            CONSTRAINT ck_checklist_template_tasks_owner_role CHECK (owner_role IN {OWNER_ROLES}),
            CONSTRAINT ck_checklist_template_tasks_due_offset_days
                CHECK (due_offset_days BETWEEN -90 AND 180),
            CONSTRAINT ck_checklist_template_tasks_action CHECK (action IN ('revoke_access')),
            -- The system completes such a task for IT, which owns it.
            CONSTRAINT ck_checklist_template_tasks_action_owner_role
                CHECK (action IS NULL OR owner_role = 'it'),
            CONSTRAINT ck_checklist_template_tasks_sort_order CHECK (sort_order >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_checklist_template_tasks_template_id_sort_order "
        "ON app.checklist_template_tasks (template_id, sort_order)"
    )


def create_checklists() -> None:
    """Create the checklists and their tasks."""
    op.execute(
        f"""
        CREATE TABLE app.checklists (
            id uuid NOT NULL DEFAULT uuidv7(),
            kind text NOT NULL,
            employee_id uuid NOT NULL,
            anchor_date date NOT NULL,
            status text NOT NULL,
            application_id uuid,
            created_by uuid,
            completed_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_checklists PRIMARY KEY (id),
            CONSTRAINT fk_checklists_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_checklists_application_id_applications
                FOREIGN KEY (application_id) REFERENCES app.applications (id),
            CONSTRAINT fk_checklists_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT ck_checklists_kind CHECK (kind IN ('onboarding', 'offboarding')),
            CONSTRAINT ck_checklists_status CHECK (status IN ('active', 'completed', 'cancelled')),
            CONSTRAINT ck_checklists_completed_at
                CHECK ((status = 'completed') = (completed_at IS NOT NULL)),
            -- Only a hire links a checklist to the application the person came from.
            CONSTRAINT ck_checklists_application_id
                CHECK (application_id IS NULL OR kind = 'onboarding')
        )
        """
    )
    # One active checklist of each kind per person.
    op.execute(
        "CREATE UNIQUE INDEX uq_checklists_employee_id_kind_active "
        "ON app.checklists (employee_id, kind) WHERE status = 'active'"
    )
    op.execute("CREATE INDEX ix_checklists_kind_status ON app.checklists (kind, status)")
    op.execute(
        f"""
        CREATE TABLE app.checklist_tasks (
            id uuid NOT NULL DEFAULT uuidv7(),
            checklist_id uuid NOT NULL,
            template_task_id uuid,
            title text NOT NULL,
            description text,
            owner_role text NOT NULL,
            assignee_id uuid,
            due_on date NOT NULL,
            action text,
            status text NOT NULL,
            done_by uuid,
            done_at timestamptz,
            note text,
            reminded_on date,
            sort_order smallint NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_checklist_tasks PRIMARY KEY (id),
            CONSTRAINT fk_checklist_tasks_checklist_id_checklists
                FOREIGN KEY (checklist_id) REFERENCES app.checklists (id),
            -- A checklist keeps its copy of a task that is removed from the template.
            CONSTRAINT fk_checklist_tasks_template_task_id_checklist_template_tasks
                FOREIGN KEY (template_task_id) REFERENCES app.checklist_template_tasks (id)
                ON DELETE SET NULL,
            CONSTRAINT fk_checklist_tasks_assignee_id_employees
                FOREIGN KEY (assignee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_checklist_tasks_done_by_users
                FOREIGN KEY (done_by) REFERENCES app.users (id),
            CONSTRAINT ck_checklist_tasks_title CHECK (char_length(title) BETWEEN 3 AND 120),
            CONSTRAINT ck_checklist_tasks_description CHECK (char_length(description) <= 1000),
            CONSTRAINT ck_checklist_tasks_owner_role CHECK (owner_role IN {OWNER_ROLES}),
            CONSTRAINT ck_checklist_tasks_action CHECK (action IN ('revoke_access')),
            CONSTRAINT ck_checklist_tasks_action_owner_role
                CHECK (action IS NULL OR owner_role = 'it'),
            CONSTRAINT ck_checklist_tasks_status CHECK (status IN ('open', 'done', 'skipped')),
            -- A closed task says when it was closed; an open one carries no completion.
            CONSTRAINT ck_checklist_tasks_done_at CHECK ((status = 'open') = (done_at IS NULL)),
            -- Whoever closed it (NULL with done_at set: the system).
            CONSTRAINT ck_checklist_tasks_done_by CHECK (done_by IS NULL OR done_at IS NOT NULL),
            CONSTRAINT ck_checklist_tasks_note CHECK (char_length(note) <= 500),
            -- A skip always says why.
            CONSTRAINT ck_checklist_tasks_skip_note CHECK (status <> 'skipped' OR note IS NOT NULL),
            CONSTRAINT ck_checklist_tasks_sort_order CHECK (sort_order >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_checklist_tasks_checklist_id_sort_order "
        "ON app.checklist_tasks (checklist_id, sort_order)"
    )
    op.execute(
        "CREATE INDEX ix_checklist_tasks_assignee_id_status "
        "ON app.checklist_tasks (assignee_id, status)"
    )
    # The daily reminder looks for open tasks that are due.
    op.execute(
        "CREATE INDEX ix_checklist_tasks_due_on_open ON app.checklist_tasks (due_on) "
        "WHERE status = 'open'"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `checklists_select`."""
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
