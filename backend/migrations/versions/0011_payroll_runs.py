"""Payroll runs: runs and their totals, payslips and their lines, anomalies and bank changes.

A run moves `draft -> computing -> computed -> in_review -> finalized -> paid`, and from
`in_review` back to `draft`. Each compute replaces the run's results: one payslip per person with
its lines, the run's totals, and the anomalies it found. Once a run is final (`finalized` or
`paid`) its results never change again. A trigger on each result table refuses every insert,
update and delete for a final run, and also for a run the writer cannot see, so the guard fails
closed; it raises SQLSTATE `VR001`. A trigger on the runs lets a finalized run move only to `paid`
(status, who and when), refuses every change to a paid run, and refuses deleting a final run.
Triggers hold the schema owner to the same rules; only TRUNCATE, which fires no row trigger,
clears final runs, as a reseed does. The HR user who finalizes a run is neither the one who asked
for its latest compute nor the one who submitted it for review, which a CHECK holds.

Who sees what: HR sees every run and all its results. Everyone else sees a run once it is final
and, of its results, only their own payslip and its lines; admins see other people's payslips only
during an audited break-glass read. Totals and anomalies stay HR's: the sums of a small department
would reveal pay. People file bank-account changes for themselves and see their own, and HR sees
all of them; only the masked number is stored. Every other change is made by the services in a
`system` block, after they have checked who may make it.

The revision also widens the lists those tables share with earlier revisions: the payroll topics
join the outbox's; all of them but `payroll.compute_requested`, which only starts the compute job,
join the kinds of notifications, emails and email preferences, and everyone who chose their email
kinds gets the new ones, as a new user would; and an approval may decide a payroll run or a
bank-account change.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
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
)
NEW_TOPICS = (
    "payroll.compute_requested",
    "payroll.computed",
    "payroll.review_requested",
    "payroll.decided",
    "payslip.released",
    "bank_change.requested",
    "bank_change.decided",
)
# Starts the compute job; nobody is notified of it.
INTERNAL_TOPICS = ("payroll.compute_requested",)
EARLIER_KINDS = EARLIER_TOPICS
NEW_KINDS = tuple(topic for topic in NEW_TOPICS if topic not in INTERNAL_TOPICS)
EARLIER_SUBJECTS = ("leave_request", "regularisation")
NEW_SUBJECTS = ("payroll_run", "bank_change")

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""
PERIOD_PATTERN = "'^[0-9]{4}-(0[1-9]|1[0-2])$'"
FINAL_STATUSES = "('finalized', 'paid')"

# The tables whose rows are a run's results, in the order they are created.
RESULT_TABLES = (
    "app.payroll_run_totals",
    "app.payslips",
    "app.payslip_lines",
    "app.payroll_anomalies",
)
# The columns a finalized run may still change on its way to `paid`.
PAID_COLUMNS = "ARRAY['status', 'paid_by', 'paid_at', 'updated_at', 'version']::text[]"

GUARD_RESULTS = """
CREATE FUNCTION app.payroll_guard_results() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
AS $$
DECLARE
    runs uuid[];
    guarded_run uuid;
    run_status text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        runs := ARRAY[NEW.run_id];
    ELSIF TG_OP = 'DELETE' THEN
        runs := ARRAY[OLD.run_id];
    ELSE
        -- Moving a row between runs needs both runs open.
        runs := ARRAY[OLD.run_id, NEW.run_id];
    END IF;
    FOREACH guarded_run IN ARRAY runs LOOP
        SELECT r.status INTO run_status FROM app.payroll_runs r WHERE r.id = guarded_run;
        -- A run the writer cannot see counts as final: the guard fails closed.
        IF NOT FOUND THEN
            RAISE EXCEPTION USING
                ERRCODE = 'VR001',
                MESSAGE = 'payroll run ' || guarded_run || ' is not visible to this writer';
        END IF;
        IF run_status IN ('finalized', 'paid') THEN
            RAISE EXCEPTION USING
                ERRCODE = 'VR001',
                MESSAGE = 'the results of payroll run ' || guarded_run || ' are final';
        END IF;
    END LOOP;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_RUN = f"""
CREATE FUNCTION app.payroll_guard_run() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IN {FINAL_STATUSES} THEN
            RAISE EXCEPTION USING
                ERRCODE = 'VR001',
                MESSAGE = 'payroll run ' || OLD.id || ' is final and cannot be deleted';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status = 'paid'
        OR (OLD.status = 'finalized' AND (
            NEW.status <> 'paid'
            OR (to_jsonb(NEW) - {PAID_COLUMNS}) IS DISTINCT FROM (to_jsonb(OLD) - {PAID_COLUMNS})
        ))
    THEN
        RAISE EXCEPTION USING
            ERRCODE = 'VR001',
            MESSAGE = 'payroll run ' || OLD.id || ' is final';
    END IF;
    RETURN NEW;
END
$$
"""

UID = "(SELECT app.current_user_id())"
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
HR = role_in("hr", "system")
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"
# Built only from this module's constants; nothing here comes from input.
RUN_IS_FINAL = (
    "EXISTS (SELECT 1 FROM app.payroll_runs r "  # noqa: S608
    f"WHERE r.id = run_id AND r.status IN {FINAL_STATUSES})"
)
PAYSLIP_IS_VISIBLE = "EXISTS (SELECT 1 FROM app.payslips p WHERE p.id = payslip_id)"
BREAK_GLASS = f"({ROLE} = 'admin' AND (SELECT app.break_glass()))"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    # Everyone may see a run once it is final: their payslip's policy needs to.
    ("app.payroll_runs", "SELECT", f"{HR} OR ({SIGNED_IN} AND status IN {FINAL_STATUSES})"),
    ("app.payroll_runs", "INSERT", HR),
    # Every transition (and taking the run's lock) runs as the system, after the service checks.
    ("app.payroll_runs", "UPDATE", SYSTEM),
    ("app.payroll_run_totals", "SELECT", HR),
    ("app.payroll_run_totals", "INSERT", SYSTEM),
    ("app.payroll_run_totals", "UPDATE", SYSTEM),
    ("app.payroll_run_totals", "DELETE", SYSTEM),
    # Pay: HR, yourself once the run is final, admins only during a break-glass read.
    (
        "app.payslips",
        "SELECT",
        f"{HR} OR (employee_id = {ME} AND {RUN_IS_FINAL}) OR {BREAK_GLASS}",
    ),
    ("app.payslips", "INSERT", SYSTEM),
    ("app.payslips", "UPDATE", SYSTEM),
    ("app.payslips", "DELETE", SYSTEM),
    ("app.payslip_lines", "SELECT", PAYSLIP_IS_VISIBLE),
    ("app.payslip_lines", "INSERT", SYSTEM),
    ("app.payslip_lines", "UPDATE", SYSTEM),
    ("app.payslip_lines", "DELETE", SYSTEM),
    ("app.payroll_anomalies", "SELECT", HR),
    ("app.payroll_anomalies", "INSERT", SYSTEM),
    ("app.payroll_anomalies", "UPDATE", SYSTEM),
    ("app.payroll_anomalies", "DELETE", SYSTEM),
    ("app.bank_change_requests", "SELECT", f"employee_id = {ME} OR {HR}"),
    ("app.bank_change_requests", "INSERT", f"employee_id = {ME} OR {SYSTEM}"),
    ("app.bank_change_requests", "UPDATE", SYSTEM),
)
PAYROLL_TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))


def upgrade() -> None:
    """Widen the shared lists, then create the payroll tables, their guards and their policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS + NEW_SUBJECTS)})",
    )
    create_runs()
    create_results()
    create_bank_changes()
    create_guards()
    secure_tables()


def downgrade() -> None:
    """Drop the payroll tables and their guards, then narrow the lists again.

    Rows of what this revision added cannot exist before it.
    """
    for table in reversed(PAYROLL_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION app.payroll_guard_results()")
    op.execute("DROP FUNCTION app.payroll_guard_run()")
    subjects = quoted(NEW_SUBJECTS)
    op.execute(f"DELETE FROM app.approvals WHERE subject_type IN ({subjects})")  # noqa: S608
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS)})",
    )
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def create_runs() -> None:
    """Create the runs: one per month, and who did what to each, when."""
    op.execute(
        f"""
        CREATE TABLE app.payroll_runs (
            id uuid NOT NULL DEFAULT uuidv7(),
            period char(7) NOT NULL,
            fy text NOT NULL,
            status text NOT NULL,
            rules_version text,
            created_by uuid NOT NULL,
            compute_requested_at timestamptz,
            compute_token uuid,
            computed_by uuid,
            computed_at timestamptz,
            progress_done integer NOT NULL DEFAULT 0,
            progress_total integer NOT NULL DEFAULT 0,
            last_error text,
            submitted_by uuid,
            submitted_at timestamptz,
            finalized_by uuid,
            finalized_at timestamptz,
            paid_by uuid,
            paid_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_payroll_runs PRIMARY KEY (id),
            CONSTRAINT uq_payroll_runs_period UNIQUE (period),
            CONSTRAINT fk_payroll_runs_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT fk_payroll_runs_computed_by_users
                FOREIGN KEY (computed_by) REFERENCES app.users (id),
            CONSTRAINT fk_payroll_runs_submitted_by_users
                FOREIGN KEY (submitted_by) REFERENCES app.users (id),
            CONSTRAINT fk_payroll_runs_finalized_by_users
                FOREIGN KEY (finalized_by) REFERENCES app.users (id),
            CONSTRAINT fk_payroll_runs_paid_by_users
                FOREIGN KEY (paid_by) REFERENCES app.users (id),
            CONSTRAINT ck_payroll_runs_period CHECK (period ~ {PERIOD_PATTERN}),
            CONSTRAINT ck_payroll_runs_fy CHECK (fy ~ '^FY[0-9]{{4}}-[0-9]{{2}}$'),
            CONSTRAINT ck_payroll_runs_status CHECK (status IN ('draft', 'computing', 'computed',
                'in_review', 'finalized', 'paid')),
            -- Four eyes: the finalizer neither asked for the latest compute nor submitted it.
            CONSTRAINT ck_payroll_runs_four_eyes CHECK (
                finalized_by IS NULL
                OR (finalized_by <> computed_by AND finalized_by <> submitted_by)
            ),
            CONSTRAINT ck_payroll_runs_final_fields CHECK (
                status NOT IN {FINAL_STATUSES}
                OR (computed_by IS NOT NULL AND submitted_by IS NOT NULL
                    AND finalized_by IS NOT NULL AND finalized_at IS NOT NULL
                    AND rules_version IS NOT NULL)
            ),
            CONSTRAINT ck_payroll_runs_paid CHECK ((status = 'paid') = (paid_by IS NOT NULL)),
            CONSTRAINT ck_payroll_runs_progress
                CHECK (0 <= progress_done AND progress_done <= progress_total),
            CONSTRAINT ck_payroll_runs_last_error CHECK (char_length(last_error) <= 500),
            -- The compute job acts only on the token of the latest request.
            CONSTRAINT ck_payroll_runs_computing CHECK (
                status <> 'computing'
                OR (compute_token IS NOT NULL AND compute_requested_at IS NOT NULL
                    AND computed_by IS NOT NULL)
            ),
            CONSTRAINT ck_payroll_runs_results CHECK (
                status NOT IN ('computed', 'in_review', 'finalized', 'paid')
                OR (computed_by IS NOT NULL AND computed_at IS NOT NULL
                    AND rules_version IS NOT NULL)
            ),
            CONSTRAINT ck_payroll_runs_review CHECK (
                status NOT IN ('in_review', 'finalized', 'paid')
                OR (submitted_by IS NOT NULL AND submitted_at IS NOT NULL)
            ),
            CONSTRAINT ck_payroll_runs_finalized_at
                CHECK ((finalized_by IS NULL) = (finalized_at IS NULL)),
            CONSTRAINT ck_payroll_runs_paid_at CHECK ((paid_by IS NULL) = (paid_at IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_payroll_runs_status ON app.payroll_runs (status)")


def create_results() -> None:
    """Create a run's results: totals, payslips with their lines, and anomalies."""
    # A projection the compute replaces, like the leave availability: no id and no version.
    op.execute(
        """
        CREATE TABLE app.payroll_run_totals (
            run_id uuid NOT NULL,
            employees integer NOT NULL,
            gross numeric(14, 2) NOT NULL,
            deductions numeric(14, 2) NOT NULL,
            net numeric(14, 2) NOT NULL,
            employer numeric(14, 2) NOT NULL,
            ctc numeric(14, 2) NOT NULL,
            lop_days numeric(8, 1) NOT NULL,
            by_department jsonb NOT NULL,
            by_component jsonb NOT NULL,
            rules_version text NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_payroll_run_totals PRIMARY KEY (run_id),
            CONSTRAINT fk_payroll_run_totals_run_id_payroll_runs
                FOREIGN KEY (run_id) REFERENCES app.payroll_runs (id),
            CONSTRAINT ck_payroll_run_totals_net CHECK (net = gross - deductions),
            CONSTRAINT ck_payroll_run_totals_amounts CHECK (
                employees >= 0 AND gross >= 0 AND deductions >= 0 AND net >= 0
                AND employer >= 0 AND ctc >= 0 AND lop_days >= 0
            )
        )
        """
    )
    # Each payslip keeps a snapshot of the person as they were that month.
    op.execute(
        f"""
        CREATE TABLE app.payslips (
            id uuid NOT NULL DEFAULT uuidv7(),
            run_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            period char(7) NOT NULL,
            employee_code text NOT NULL,
            employee_name text NOT NULL,
            title text NOT NULL,
            grade text NOT NULL,
            department_id uuid NOT NULL,
            department_name text NOT NULL,
            location_id uuid NOT NULL,
            location_name text NOT NULL,
            state char(2) NOT NULL,
            structure_id uuid,
            structure_name text NOT NULL,
            pan_masked text,
            bank_masked text,
            working_days numeric(4, 1) NOT NULL,
            eligible_days numeric(4, 1) NOT NULL,
            lop_days numeric(4, 1) NOT NULL,
            paid_days numeric(4, 1) NOT NULL,
            monthly_ctc numeric(12, 2) NOT NULL,
            gross numeric(12, 2) NOT NULL,
            deductions numeric(12, 2) NOT NULL,
            net numeric(12, 2) NOT NULL,
            employer numeric(12, 2) NOT NULL,
            esi_eligible boolean NOT NULL,
            tax jsonb NOT NULL,
            rules_version text NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_payslips PRIMARY KEY (id),
            CONSTRAINT uq_payslips_run_id_employee_id UNIQUE (run_id, employee_id),
            -- Lines name their payslip and its run together, so a line is always in its
            -- payslip's run and the guard reads the right run.
            CONSTRAINT uq_payslips_id_run_id UNIQUE (id, run_id),
            CONSTRAINT fk_payslips_run_id_payroll_runs
                FOREIGN KEY (run_id) REFERENCES app.payroll_runs (id),
            CONSTRAINT fk_payslips_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_payslips_department_id_departments
                FOREIGN KEY (department_id) REFERENCES app.departments (id),
            CONSTRAINT fk_payslips_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id),
            CONSTRAINT fk_payslips_structure_id_salary_structures
                FOREIGN KEY (structure_id) REFERENCES app.salary_structures (id),
            CONSTRAINT ck_payslips_period CHECK (period ~ {PERIOD_PATTERN}),
            CONSTRAINT ck_payslips_state CHECK (state ~ '^[A-Z]{{2}}$'),
            -- Only masked values are ever copied: the last four characters stay visible.
            CONSTRAINT ck_payslips_bank_masked CHECK (bank_masked ~ '^X{{4,}}[0-9]{{4}}$'),
            CONSTRAINT ck_payslips_pan_masked CHECK (pan_masked ~ '^X{{6}}[0-9]{{3}}[A-Z]$'),
            CONSTRAINT ck_payslips_net CHECK (net = gross - deductions),
            CONSTRAINT ck_payslips_amounts CHECK (
                monthly_ctc >= 0 AND gross >= 0 AND deductions >= 0 AND net >= 0
                AND employer >= 0
            ),
            CONSTRAINT ck_payslips_days CHECK (
                0 <= lop_days AND lop_days <= eligible_days AND eligible_days <= working_days
            ),
            CONSTRAINT ck_payslips_paid_days CHECK (paid_days = eligible_days - lop_days)
        )
        """
    )
    op.execute("CREATE INDEX ix_payslips_employee_id_period ON app.payslips (employee_id, period)")
    op.execute(
        f"""
        CREATE TABLE app.payslip_lines (
            id uuid NOT NULL DEFAULT uuidv7(),
            run_id uuid NOT NULL,
            payslip_id uuid NOT NULL,
            kind text NOT NULL,
            code text NOT NULL,
            label text NOT NULL,
            amount numeric(12, 2) NOT NULL,
            basis jsonb NOT NULL,
            sort_order smallint NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_payslip_lines PRIMARY KEY (id),
            CONSTRAINT uq_payslip_lines_payslip_id_code UNIQUE (payslip_id, code),
            CONSTRAINT fk_payslip_lines_run_id_payroll_runs
                FOREIGN KEY (run_id) REFERENCES app.payroll_runs (id),
            CONSTRAINT fk_payslip_lines_payslip_id_run_id_payslips
                FOREIGN KEY (payslip_id, run_id) REFERENCES app.payslips (id, run_id)
                ON DELETE CASCADE,
            CONSTRAINT ck_payslip_lines_kind CHECK (kind IN ('earning', 'deduction', 'employer')),
            CONSTRAINT ck_payslip_lines_code CHECK (code ~ '^[A-Z][A-Z0-9_]{{1,23}}$'),
            CONSTRAINT ck_payslip_lines_amount CHECK (amount >= 0)
        )
        """
    )
    op.execute("CREATE INDEX ix_payslip_lines_run_id ON app.payslip_lines (run_id)")
    op.execute(
        f"""
        CREATE TABLE app.payroll_anomalies (
            id uuid NOT NULL DEFAULT uuidv7(),
            run_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            rule text NOT NULL,
            severity text NOT NULL,
            details jsonb NOT NULL,
            status text NOT NULL,
            note text,
            decided_by uuid,
            decided_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_payroll_anomalies PRIMARY KEY (id),
            CONSTRAINT uq_payroll_anomalies_run_id_employee_id_rule
                UNIQUE (run_id, employee_id, rule),
            CONSTRAINT fk_payroll_anomalies_run_id_payroll_runs
                FOREIGN KEY (run_id) REFERENCES app.payroll_runs (id),
            CONSTRAINT fk_payroll_anomalies_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_payroll_anomalies_decided_by_users
                FOREIGN KEY (decided_by) REFERENCES app.users (id),
            CONSTRAINT ck_payroll_anomalies_rule CHECK (rule IN ('net_change', 'net_not_positive',
                'lop_over', 'tds_jump', 'esi_flip', 'missing_bank', 'proration_mismatch',
                'compute_error')),
            CONSTRAINT ck_payroll_anomalies_severity CHECK (severity IN ('low', 'medium', 'high')),
            CONSTRAINT ck_payroll_anomalies_status CHECK (status IN ('open', 'accepted', 'fixed')),
            CONSTRAINT ck_payroll_anomalies_note CHECK (char_length(note) BETWEEN 10 AND 500),
            -- Accepted means someone accepted it with a note; reopening or fixing clears both.
            CONSTRAINT ck_payroll_anomalies_accepted CHECK (
                (status = 'accepted') = (note IS NOT NULL AND decided_by IS NOT NULL)
            ),
            CONSTRAINT ck_payroll_anomalies_decided_at
                CHECK ((decided_by IS NULL) = (decided_at IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_payroll_anomalies_run_id_status_severity "
        "ON app.payroll_anomalies (run_id, status, severity)"
    )


def create_bank_changes() -> None:
    """Create bank-account change requests; the full account number is never stored."""
    op.execute(
        f"""
        CREATE TABLE app.bank_change_requests (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            account_masked text NOT NULL,
            reason text,
            status text NOT NULL,
            decided_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_bank_change_requests PRIMARY KEY (id),
            CONSTRAINT fk_bank_change_requests_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            -- The same rule as the private record's masked bank account.
            CONSTRAINT ck_bank_change_requests_account_masked
                CHECK (account_masked ~ '^X{{4,}}[0-9]{{4}}$'),
            CONSTRAINT ck_bank_change_requests_reason CHECK (char_length(reason) <= 200),
            CONSTRAINT ck_bank_change_requests_status
                CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
            CONSTRAINT ck_bank_change_requests_decided_at
                CHECK ((status = 'pending') = (decided_at IS NULL))
        )
        """
    )
    # One open change per person: a second one waits until the first is decided or cancelled.
    op.execute(
        "CREATE UNIQUE INDEX uq_bank_change_requests_employee_id_pending "
        "ON app.bank_change_requests (employee_id) WHERE status = 'pending'"
    )


def create_guards() -> None:
    """Create the triggers that keep a final run, and its results, as they are."""
    op.execute(GUARD_RESULTS)
    op.execute(GUARD_RUN)
    op.execute(
        "CREATE TRIGGER payroll_runs_guard BEFORE UPDATE OR DELETE ON app.payroll_runs "
        "FOR EACH ROW EXECUTE FUNCTION app.payroll_guard_run()"
    )
    for table in RESULT_TABLES:
        name = table.split(".")[1]
        op.execute(
            f"CREATE TRIGGER {name}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION app.payroll_guard_results()"
        )


def secure_tables() -> None:
    """Enable row-level security, create the policies and narrow the grants."""
    for table in PAYROLL_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # Runs are history and bank changes are cancelled, never deleted.
    op.execute("REVOKE DELETE ON app.payroll_runs FROM verve_app")
    op.execute("REVOKE DELETE ON app.bank_change_requests FROM verve_app")


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `payslips_select`."""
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


# The SQL below is built from this file's constants only.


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
