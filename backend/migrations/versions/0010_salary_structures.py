"""Salary structures: how an annual CTC splits into pay components.

A structure gives basic as a share of CTC and HRA as a share of basic; the special allowance is
what is left after basic, HRA and (when it is inside CTC) the employer's provident fund, so basic
and HRA together must leave room for it. At most one structure is the default, and the default is
always active: a pay revision without a structure uses whichever structure is the default when
payroll is computed.

Structures are templates with nothing personal in them, so every signed-in user may read them;
HR creates and edits them, and nobody deletes one, because pay revisions and payslips refer to
them. Each pay revision may now name its structure (`compensations.structure_id`); the revisions
written before keep none, and so use the default.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

UID = "(SELECT app.current_user_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


HR = role_in("hr", "system")
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.salary_structures", "SELECT", SIGNED_IN),
    ("app.salary_structures", "INSERT", HR),
    ("app.salary_structures", "UPDATE", HR),
)


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `salary_structures_select`."""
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


def upgrade() -> None:
    """Create the salary structures, let pay revisions name one, and secure the table."""
    op.execute(
        f"""
        CREATE TABLE app.salary_structures (
            id uuid NOT NULL DEFAULT uuidv7(),
            name text NOT NULL,
            basic_pct numeric(5, 4) NOT NULL,
            hra_pct_of_basic numeric(5, 4) NOT NULL,
            employer_pf_in_ctc boolean NOT NULL DEFAULT true,
            is_default boolean NOT NULL DEFAULT false,
            active boolean NOT NULL DEFAULT true,{ENTITY_COLUMNS},
            CONSTRAINT pk_salary_structures PRIMARY KEY (id),
            CONSTRAINT uq_salary_structures_name UNIQUE (name),
            CONSTRAINT ck_salary_structures_name CHECK (char_length(name) BETWEEN 3 AND 60),
            CONSTRAINT ck_salary_structures_basic_pct CHECK (basic_pct > 0 AND basic_pct <= 1),
            CONSTRAINT ck_salary_structures_hra_pct_of_basic
                CHECK (hra_pct_of_basic BETWEEN 0 AND 1),
            -- Basic and HRA leave room for the special allowance and the employer's PF.
            CONSTRAINT ck_salary_structures_room_for_special
                CHECK (basic_pct * (1 + hra_pct_of_basic) < 1),
            -- Revisions without a structure use the default, so the default must stay usable.
            CONSTRAINT ck_salary_structures_default_active CHECK (active OR NOT is_default)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_salary_structures_is_default ON app.salary_structures "
        "(is_default) WHERE is_default"
    )
    op.execute(
        "ALTER TABLE app.compensations ADD COLUMN structure_id uuid, "
        "ADD CONSTRAINT fk_compensations_structure_id_salary_structures "
        "FOREIGN KEY (structure_id) REFERENCES app.salary_structures (id)"
    )
    op.execute("ALTER TABLE app.salary_structures ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    # Pay revisions and payslips refer to structures; a structure is retired, never deleted.
    op.execute("REVOKE DELETE ON app.salary_structures FROM verve_app")


def downgrade() -> None:
    """Drop the pay revisions' structure and the structures, with their policies."""
    op.execute("ALTER TABLE app.compensations DROP COLUMN structure_id")
    op.execute("DROP TABLE app.salary_structures")
