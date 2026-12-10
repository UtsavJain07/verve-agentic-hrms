"""Org: departments, locations, employees, private records, pay, job history and the hierarchy.

`app.reporting_closure` holds one row per (manager above, person below) pair, with the number of
levels between them, plus a depth-0 row per person. A trigger on `employees` keeps it exact in the
same transaction as every hire and every change of manager, and refuses a change that would make
someone report to their own report (`reporting cycle`). Row-level security checks "is this person
in my reporting subtree?" with one indexed lookup in this table.

Search uses a trigram index on the name (substring and typo-tolerant matches) and a full-text
vector over name, title and skills.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# Concurrent changes to the hierarchy are serialized: two moves that are each fine on their own
# could otherwise form a cycle together, or a hire could attach to ancestors a move is removing.
CLOSURE_TRIGGER = """
CREATE FUNCTION app.employees_closure() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('verve.reporting_closure', 0));
    IF TG_OP = 'INSERT' THEN
        INSERT INTO app.reporting_closure (ancestor_id, descendant_id, depth)
        SELECT NEW.id, NEW.id, 0
        UNION ALL
        SELECT up.ancestor_id, NEW.id, up.depth + 1
        FROM app.reporting_closure up
        WHERE up.descendant_id = NEW.manager_id;
        RETURN NULL;
    END IF;

    IF NEW.manager_id IS NOT DISTINCT FROM OLD.manager_id THEN
        RETURN NULL;
    END IF;
    IF NEW.manager_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM app.reporting_closure
        WHERE ancestor_id = NEW.id AND descendant_id = NEW.manager_id
    ) THEN
        RAISE EXCEPTION 'reporting cycle' USING ERRCODE = 'check_violation';
    END IF;

    -- Detach the moved subtree from every old ancestor of the moved person.
    DELETE FROM app.reporting_closure link
    USING app.reporting_closure below, app.reporting_closure above
    WHERE below.ancestor_id = NEW.id
      AND above.descendant_id = NEW.id
      AND above.depth > 0
      AND link.ancestor_id = above.ancestor_id
      AND link.descendant_id = below.descendant_id;

    -- Attach it under the new manager and every ancestor of the new manager.
    INSERT INTO app.reporting_closure (ancestor_id, descendant_id, depth)
    SELECT above.ancestor_id, below.descendant_id, above.depth + below.depth + 1
    FROM app.reporting_closure above
    JOIN app.reporting_closure below ON below.ancestor_id = NEW.id
    WHERE above.descendant_id = NEW.manager_id;
    RETURN NULL;
END
$$
"""

# The full-text vector: the name matters most, then the title, then the skills.
SEARCH_VECTOR = """
    setweight(to_tsvector('simple'::regconfig,
        first_name || ' ' || last_name || ' ' || coalesce(preferred_name, '')), 'A')
    || setweight(to_tsvector('simple'::regconfig, title), 'B')
    || setweight(to_tsvector('simple'::regconfig, app.skills_text(skills)), 'C')
"""


def upgrade() -> None:
    """Create the org tables, the hierarchy trigger and the search indexes."""
    op.execute(
        f"""
        CREATE TABLE app.departments (
            id uuid NOT NULL DEFAULT uuidv7(),
            name text NOT NULL,
            code text NOT NULL,
            parent_id uuid,
            head_employee_id uuid,
            hue smallint NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_departments PRIMARY KEY (id),
            CONSTRAINT uq_departments_code UNIQUE (code),
            CONSTRAINT fk_departments_parent_id_departments
                FOREIGN KEY (parent_id) REFERENCES app.departments (id),
            CONSTRAINT ck_departments_code CHECK (code ~ '^[A-Z][A-Z0-9]{{1,9}}$'),
            CONSTRAINT ck_departments_hue CHECK (hue BETWEEN 0 AND 7),
            CONSTRAINT ck_departments_not_own_parent CHECK (parent_id <> id)
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.locations (
            id uuid NOT NULL DEFAULT uuidv7(),
            name text NOT NULL,
            city text NOT NULL,
            state_code text NOT NULL,
            timezone text NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_locations PRIMARY KEY (id),
            CONSTRAINT ck_locations_state_code CHECK (state_code ~ '^[A-Z]{{2}}$')
        )
        """
    )
    # array_to_string is only STABLE in general; for text[] it never changes, and generated
    # columns need an IMMUTABLE expression.
    op.execute(
        "CREATE FUNCTION app.skills_text(skills text[]) RETURNS text "
        "LANGUAGE sql IMMUTABLE SET search_path = pg_catalog "
        "AS $$ SELECT array_to_string(skills, ' ') $$"
    )
    op.execute(
        f"""
        CREATE TABLE app.employees (
            id uuid NOT NULL DEFAULT uuidv7(),
            code text NOT NULL,
            first_name text NOT NULL,
            last_name text NOT NULL,
            preferred_name text,
            work_email citext NOT NULL,
            title text NOT NULL,
            grade text NOT NULL,
            department_id uuid NOT NULL,
            location_id uuid NOT NULL,
            manager_id uuid,
            employment_type text NOT NULL,
            status text NOT NULL,
            join_date date NOT NULL,
            exit_date date,
            exit_reason text,
            skills text[] NOT NULL DEFAULT '{{}}',
            tile_color text NOT NULL,
            search tsvector GENERATED ALWAYS AS ({SEARCH_VECTOR}) STORED,{ENTITY_COLUMNS},
            CONSTRAINT pk_employees PRIMARY KEY (id),
            CONSTRAINT uq_employees_code UNIQUE (code),
            CONSTRAINT uq_employees_work_email UNIQUE (work_email),
            CONSTRAINT fk_employees_department_id_departments
                FOREIGN KEY (department_id) REFERENCES app.departments (id),
            CONSTRAINT fk_employees_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id),
            CONSTRAINT fk_employees_manager_id_employees
                FOREIGN KEY (manager_id) REFERENCES app.employees (id),
            CONSTRAINT ck_employees_code CHECK (code ~ '^EMP-[0-9]{{4,}}$'),
            CONSTRAINT ck_employees_employment_type
                CHECK (employment_type IN ('full_time', 'part_time', 'contract', 'intern')),
            CONSTRAINT ck_employees_status CHECK (status IN ('active', 'notice', 'exited')),
            CONSTRAINT ck_employees_not_own_manager CHECK (manager_id <> id),
            CONSTRAINT ck_employees_exit_date CHECK (status <> 'exited' OR exit_date IS NOT NULL),
            CONSTRAINT ck_employees_exit_after_join
                CHECK (exit_date IS NULL OR exit_date >= join_date),
            CONSTRAINT ck_employees_tile_color CHECK (tile_color ~ '^#[0-9a-f]{{6}}$')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_employees_name_trgm ON app.employees USING gin "
        "((lower(first_name || ' ' || last_name || ' ' || coalesce(preferred_name, ''))) "
        "gin_trgm_ops)"
    )
    op.execute("CREATE INDEX ix_employees_code_trgm ON app.employees USING gin (code gin_trgm_ops)")
    op.execute(
        "CREATE INDEX ix_employees_work_email_trgm ON app.employees USING gin "
        "((lower(work_email::text)) gin_trgm_ops)"
    )
    op.execute("CREATE INDEX ix_employees_search ON app.employees USING gin (search)")
    op.execute("CREATE INDEX ix_employees_manager_id ON app.employees (manager_id)")
    op.execute("CREATE INDEX ix_employees_department_id ON app.employees (department_id)")
    op.execute("CREATE INDEX ix_employees_location_id ON app.employees (location_id)")
    # The directory's default order, for keyset pagination.
    op.execute(
        "CREATE INDEX ix_employees_sort_name ON app.employees "
        "((lower(first_name || ' ' || last_name)), id)"
    )
    # Departments and employees refer to each other; the head is checked at commit, so both
    # can be created in one transaction.
    op.execute(
        "ALTER TABLE app.departments ADD CONSTRAINT fk_departments_head_employee_id_employees "
        "FOREIGN KEY (head_employee_id) REFERENCES app.employees (id) "
        "DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute(
        "ALTER TABLE app.users ADD CONSTRAINT fk_users_employee_id_employees "
        "FOREIGN KEY (employee_id) REFERENCES app.employees (id)"
    )
    op.execute(
        f"""
        CREATE TABLE app.employee_private (
            employee_id uuid NOT NULL,
            personal_email text,
            phone text,
            dob date,
            address jsonb,
            emergency jsonb,
            bank_masked text,
            pan_masked text,{ENTITY_COLUMNS},
            CONSTRAINT pk_employee_private PRIMARY KEY (employee_id),
            CONSTRAINT fk_employee_private_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            -- Only masked values are ever stored: the last four characters stay visible.
            CONSTRAINT ck_employee_private_bank_masked CHECK (bank_masked ~ '^X{{4,}}[0-9]{{4}}$'),
            CONSTRAINT ck_employee_private_pan_masked
                CHECK (pan_masked ~ '^X{{6}}[0-9]{{3}}[A-Z]$')
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE app.compensations (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            effective_from date NOT NULL,
            annual_ctc numeric(12, 2) NOT NULL,
            currency char(3) NOT NULL DEFAULT 'INR',
            reason text NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_compensations PRIMARY KEY (id),
            CONSTRAINT uq_compensations_employee_id_effective_from
                UNIQUE (employee_id, effective_from),
            CONSTRAINT fk_compensations_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT ck_compensations_annual_ctc CHECK (annual_ctc > 0),
            CONSTRAINT ck_compensations_currency CHECK (currency ~ '^[A-Z]{{3}}$')
        )
        """
    )
    # Pay history is insert-only for the app: a correction is a new effective-dated row.
    op.execute("REVOKE UPDATE, DELETE ON app.compensations FROM verve_app")
    op.execute(
        f"""
        CREATE TABLE app.job_history (
            id uuid NOT NULL DEFAULT uuidv7(),
            employee_id uuid NOT NULL,
            effective_from date NOT NULL,
            department_id uuid NOT NULL,
            title text NOT NULL,
            grade text NOT NULL,
            manager_id uuid,
            location_id uuid NOT NULL,
            reason text NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_job_history PRIMARY KEY (id),
            CONSTRAINT fk_job_history_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            CONSTRAINT fk_job_history_department_id_departments
                FOREIGN KEY (department_id) REFERENCES app.departments (id),
            CONSTRAINT fk_job_history_manager_id_employees
                FOREIGN KEY (manager_id) REFERENCES app.employees (id),
            CONSTRAINT fk_job_history_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id),
            CONSTRAINT ck_job_history_reason
                CHECK (reason IN ('join', 'transfer', 'promotion', 'exit'))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_job_history_employee_id_effective_from "
        "ON app.job_history (employee_id, effective_from)"
    )
    op.execute(
        """
        CREATE TABLE app.reporting_closure (
            ancestor_id uuid NOT NULL,
            descendant_id uuid NOT NULL,
            depth integer NOT NULL,
            CONSTRAINT pk_reporting_closure PRIMARY KEY (ancestor_id, descendant_id),
            CONSTRAINT ck_reporting_closure_depth CHECK (depth >= 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_reporting_closure_descendant_id_ancestor_id "
        "ON app.reporting_closure (descendant_id, ancestor_id)"
    )
    op.execute(CLOSURE_TRIGGER)
    op.execute(
        "CREATE TRIGGER employees_closure AFTER INSERT OR UPDATE OF manager_id ON app.employees "
        "FOR EACH ROW EXECUTE FUNCTION app.employees_closure()"
    )


def downgrade() -> None:
    """Drop the org tables, the trigger and the helper function."""
    op.execute("DROP TRIGGER employees_closure ON app.employees")
    op.execute("DROP FUNCTION app.employees_closure()")
    op.execute("DROP TABLE app.reporting_closure")
    op.execute("DROP TABLE app.job_history")
    op.execute("DROP TABLE app.compensations")
    op.execute("DROP TABLE app.employee_private")
    op.execute("ALTER TABLE app.users DROP CONSTRAINT fk_users_employee_id_employees")
    op.execute(
        "ALTER TABLE app.departments DROP CONSTRAINT fk_departments_head_employee_id_employees"
    )
    op.execute("DROP TABLE app.employees")
    op.execute("DROP FUNCTION app.skills_text(text[])")
    op.execute("DROP TABLE app.locations")
    op.execute("DROP TABLE app.departments")
