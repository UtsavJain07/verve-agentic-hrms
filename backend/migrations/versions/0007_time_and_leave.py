"""Time and leave: holidays, attendance, regularisations, leave types, the ledger and requests.

Balances are never stored. Each employee's balance of a leave type is the sum of their entries
in `app.leave_ledger`, a table the app may insert into but never change. A partial unique index
per periodic entry type (accrual, expiry, opening balance) makes the jobs that write them safe to
run twice.

Overlapping leave is refused by the database itself. Every request covers a range of half-day
slots: slot number = days since 2000-01-01 x 2, plus 1 for the second half of a day, and the
range runs from the first slot taken up to (not including) the slot after the last one. An
exclusion constraint forbids two pending or approved requests of one employee whose ranges
overlap, so a first-half and a second-half request on the same date both fit.

`app.availability` is the public projection of leave: who is out and when, with no leave type,
reason or balance, written in the same transaction as every change of a request.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The first and last half-day slot a request takes, from its dates and halves.
FIRST_SLOT = (
    "(start_date - DATE '2000-01-01') * 2 + CASE start_half WHEN 'second' THEN 1 ELSE 0 END"
)
LAST_SLOT = "(end_date - DATE '2000-01-01') * 2 + CASE end_half WHEN 'second' THEN 1 ELSE 0 END"


def upgrade() -> None:
    """Create the time and leave tables."""
    create_time_tables()
    create_leave_tables()


def create_time_tables() -> None:
    """Create holidays, attendance and regularisations."""
    op.execute(
        f"""
        CREATE TABLE app.holidays (
            id uuid NOT NULL DEFAULT uuidv7(),
            location_id uuid NOT NULL,
            date date NOT NULL,
            name text NOT NULL,
            optional boolean NOT NULL DEFAULT false,{ENTITY_COLUMNS},
            CONSTRAINT pk_holidays PRIMARY KEY (id),
            CONSTRAINT uq_holidays_location_id_date UNIQUE (location_id, date),
            CONSTRAINT fk_holidays_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.attendance (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            work_date date NOT NULL,
            status text NOT NULL,
            check_in timestamptz,
            check_out timestamptz,
            minutes integer,
            mode text,
            source text NOT NULL,
            note text,{ENTITY_COLUMNS},
            CONSTRAINT pk_attendance PRIMARY KEY (id),
            CONSTRAINT uq_attendance_employee_id_work_date UNIQUE (employee_id, work_date),
            CONSTRAINT fk_attendance_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT ck_attendance_status CHECK (status IN ('present', 'wfh', 'half_day',
                'absent', 'on_leave', 'holiday', 'weekend', 'needs_regularisation')),
            CONSTRAINT ck_attendance_mode CHECK (mode IN ('office', 'wfh')),
            CONSTRAINT ck_attendance_source
                CHECK (source IN ('web', 'regularisation', 'system', 'seed')),
            CONSTRAINT ck_attendance_check_out_after_check_in
                CHECK (check_out IS NULL OR (check_in IS NOT NULL AND check_out >= check_in)),
            CONSTRAINT ck_attendance_minutes CHECK (minutes IS NULL OR minutes >= 0)
        )
        """
    )
    # The nightly job looks for punches that were never closed.
    op.execute(
        "CREATE INDEX ix_attendance_open ON app.attendance (work_date) "
        "WHERE check_in IS NOT NULL AND check_out IS NULL"
    )
    op.execute(
        f"""
        CREATE TABLE app.regularisations (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            work_date date NOT NULL,
            requested jsonb NOT NULL,
            reason text NOT NULL,
            status text NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_regularisations PRIMARY KEY (id),
            CONSTRAINT fk_regularisations_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT ck_regularisations_status
                CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled'))
        )
        """
    )
    # One open correction per day: a second one waits until the first is decided or withdrawn.
    op.execute(
        "CREATE UNIQUE INDEX uq_regularisations_employee_id_work_date_pending "
        "ON app.regularisations (employee_id, work_date) WHERE status = 'pending'"
    )


def create_leave_tables() -> None:
    """Create leave types, the ledger, the lock rows, requests and the availability projection."""
    op.execute(
        f"""
        CREATE TABLE app.leave_types (
            id uuid NOT NULL DEFAULT uuidv7(),
            code text NOT NULL,
            name text NOT NULL,
            annual_quota numeric(5, 2) NOT NULL,
            accrual text NOT NULL,
            carry_forward_cap numeric(5, 2) NOT NULL DEFAULT 0,
            encashable boolean NOT NULL DEFAULT false,
            half_day_allowed boolean NOT NULL DEFAULT true,
            max_consecutive integer,
            doc_after_days integer,
            paid boolean NOT NULL DEFAULT true,
            allow_negative boolean NOT NULL DEFAULT false,
            active boolean NOT NULL DEFAULT true,{ENTITY_COLUMNS},
            CONSTRAINT pk_leave_types PRIMARY KEY (id),
            CONSTRAINT uq_leave_types_code UNIQUE (code),
            CONSTRAINT ck_leave_types_code CHECK (code ~ '^[A-Z]{{2,5}}$'),
            CONSTRAINT ck_leave_types_accrual CHECK (accrual IN ('monthly', 'upfront')),
            CONSTRAINT ck_leave_types_annual_quota CHECK (annual_quota BETWEEN 0 AND 366),
            CONSTRAINT ck_leave_types_carry_forward_cap
                CHECK (carry_forward_cap BETWEEN 0 AND 366),
            CONSTRAINT ck_leave_types_max_consecutive CHECK (max_consecutive > 0),
            CONSTRAINT ck_leave_types_doc_after_days CHECK (doc_after_days > 0)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.leave_ledger (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            leave_type_id uuid NOT NULL,
            entry_type text NOT NULL,
            days numeric(5, 2) NOT NULL,
            period text NOT NULL,
            ref_type text,
            ref_id uuid,
            note text,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_leave_ledger PRIMARY KEY (id),
            CONSTRAINT fk_leave_ledger_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_leave_ledger_leave_type_id_leave_types
                FOREIGN KEY (leave_type_id) REFERENCES app.leave_types (id),
            CONSTRAINT ck_leave_ledger_entry_type CHECK (entry_type IN ('accrual', 'consume',
                'reverse', 'adjust', 'carry_forward', 'expire')),
            -- Credits are positive and debits negative, so the balance is a plain sum.
            CONSTRAINT ck_leave_ledger_sign CHECK (
                (entry_type IN ('accrual', 'carry_forward', 'reverse') AND days > 0)
                OR (entry_type IN ('consume', 'expire') AND days < 0)
                OR (entry_type = 'adjust' AND days <> 0)
            ),
            CONSTRAINT ck_leave_ledger_period CHECK (period ~ '^[0-9]{4}(-[0-9]{2})?$'),
            CONSTRAINT ck_leave_ledger_ref
                CHECK ((ref_type IS NULL) = (ref_id IS NULL) AND ref_type IN ('leave_request'))
        )
        """
    )
    # The periodic entries are written once per employee, type and period, whoever runs the job.
    for entry_type in ("accrual", "expire", "carry_forward"):
        op.execute(
            f"CREATE UNIQUE INDEX uq_leave_ledger_{entry_type} ON app.leave_ledger "
            f"(employee_id, leave_type_id, period) WHERE entry_type = '{entry_type}'"
        )
    op.execute(
        "CREATE INDEX ix_leave_ledger_employee_id_leave_type_id "
        "ON app.leave_ledger (employee_id, leave_type_id)"
    )
    op.execute(
        """
        CREATE TABLE app.leave_locks (
            employee_id uuid NOT NULL,
            CONSTRAINT pk_leave_locks PRIMARY KEY (employee_id),
            CONSTRAINT fk_leave_locks_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.leave_requests (
            id uuid NOT NULL DEFAULT uuidv7(),
            code text NOT NULL,
            employee_id uuid NOT NULL,
            leave_type_id uuid NOT NULL,
            start_date date NOT NULL,
            end_date date NOT NULL,
            start_half text NOT NULL,
            end_half text NOT NULL,
            slots int4range GENERATED ALWAYS AS (int4range({FIRST_SLOT}, {LAST_SLOT} + 1)) STORED,
            days numeric(5, 2) NOT NULL,
            reason text NOT NULL,
            status text NOT NULL,
            decided_at timestamptz,{ENTITY_COLUMNS},
            CONSTRAINT pk_leave_requests PRIMARY KEY (id),
            CONSTRAINT uq_leave_requests_code UNIQUE (code),
            CONSTRAINT fk_leave_requests_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_leave_requests_leave_type_id_leave_types
                FOREIGN KEY (leave_type_id) REFERENCES app.leave_types (id),
            CONSTRAINT ck_leave_requests_code CHECK (code ~ '^LV-[0-9]{{4,}}$'),
            CONSTRAINT ck_leave_requests_start_half CHECK (start_half IN ('first', 'second')),
            CONSTRAINT ck_leave_requests_end_half CHECK (end_half IN ('first', 'second')),
            CONSTRAINT ck_leave_requests_status
                CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
            CONSTRAINT ck_leave_requests_days CHECK (days > 0),
            CONSTRAINT ck_leave_requests_dates CHECK (
                end_date > start_date OR (end_date = start_date AND start_half <= end_half)
            ),
            CONSTRAINT ex_leave_requests_overlap EXCLUDE USING gist
                (employee_id WITH =, slots WITH &&) WHERE (status IN ('pending', 'approved'))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_leave_requests_employee_id_start_date "
        "ON app.leave_requests (employee_id, start_date)"
    )
    op.execute(
        """
        CREATE TABLE app.availability (
            request_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            starts_on date NOT NULL,
            ends_on date NOT NULL,
            half_day_start boolean NOT NULL,
            half_day_end boolean NOT NULL,
            status text NOT NULL,
            CONSTRAINT pk_availability PRIMARY KEY (request_id),
            CONSTRAINT fk_availability_request_id_leave_requests
                FOREIGN KEY (request_id) REFERENCES app.leave_requests (id),
            CONSTRAINT fk_availability_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT ck_availability_status CHECK (status IN ('pending', 'approved')),
            CONSTRAINT ck_availability_dates CHECK (ends_on >= starts_on)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_availability_starts_on_ends_on ON app.availability (starts_on, ends_on)"
    )
    op.execute("CREATE INDEX ix_availability_employee_id ON app.availability (employee_id)")


def downgrade() -> None:
    """Drop the time and leave tables."""
    op.execute("DROP TABLE app.availability")
    op.execute("DROP TABLE app.leave_requests")
    op.execute("DROP TABLE app.leave_locks")
    op.execute("DROP TABLE app.leave_ledger")
    op.execute("DROP TABLE app.leave_types")
    op.execute("DROP TABLE app.regularisations")
    op.execute("DROP TABLE app.attendance")
    op.execute("DROP TABLE app.holidays")
