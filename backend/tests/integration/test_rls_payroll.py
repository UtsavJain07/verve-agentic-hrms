"""Payroll's row-level security, guard triggers and four-eyes CHECK, by raw SQL as the app role.

The seeded company is copied once for this module, with a run in each state and two bank-account
changes (`testkit.payroll`). Every statement runs in a transaction that is rolled back, and every
context takes turns on one pooled connection, so no context may leak into the next.
"""

from collections.abc import Iterator
from typing import Any, Final

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.payroll import (
    CHECK_VIOLATION,
    GUARDED,
    RECORD_FINAL,
    PayrollRows,
    add_payroll_rows,
    attempt,
    one_connection,
    owner_attempt,
    visible_rows,
)
from testkit.rls import CHANGED, REFUSED, UNCHANGED, persona_principals, user_context
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url, transaction, violated_constraint
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

# Who acts, in the order of the outcome strings below; `break_glass` is Kabir during an admin's
# audited break-glass read.
WHO: Final = ("nobody", "priya", "arjun", "meera", "kabir", "break_glass", "system")
PERSONAS: Final = {
    "priya": Persona.PRIYA,  # employee, reports to Arjun
    "arjun": Persona.ARJUN,  # manager
    "meera": Persona.MEERA,  # hr
    "kabir": Persona.KABIR,  # admin
    "break_glass": Persona.KABIR,
}

ALL: Final = "true"
NONE: Final = "false"
FINAL: Final = "status IN ('finalized', 'paid')"
FINAL_RUNS: Final = f"SELECT id FROM app.payroll_runs WHERE {FINAL}"  # noqa: S608
THEIR_RECORD: Final = "employee_id = %(employee)s"
THEIR_RELEASED_PAYSLIPS: Final = f"employee_id = %(employee)s AND run_id IN ({FINAL_RUNS})"
LINES_OF_THEIR_RELEASED_PAYSLIPS: Final = (
    f"payslip_id IN (SELECT id FROM app.payslips WHERE {THEIR_RELEASED_PAYSLIPS})"  # noqa: S608
)
HR_AND_THE_SYSTEM: Final = dict.fromkeys(WHO, NONE) | {"meera": ALL, "system": ALL}
# Which rows each of WHO sees, as a condition the owner (who bypasses the policies) can count.
READS: Final = {
    # Templates, nothing personal.
    "app.salary_structures": {"nobody": NONE} | dict.fromkeys(WHO[1:], ALL),
    # A run is HR's until it is final; then everyone may see it, so their payslip's policy can.
    "app.payroll_runs": {"nobody": NONE, "meera": ALL, "system": ALL}
    | dict.fromkeys(("priya", "arjun", "kabir", "break_glass"), FINAL),
    # A small department's sums would reveal pay.
    "app.payroll_run_totals": HR_AND_THE_SYSTEM,
    # Pay: HR, yourself once released, admins only in a break-glass read; managers never.
    "app.payslips": {"nobody": NONE, "meera": ALL, "break_glass": ALL, "system": ALL}
    | dict.fromkeys(("priya", "arjun", "kabir"), THEIR_RELEASED_PAYSLIPS),
    "app.payslip_lines": {"nobody": NONE, "meera": ALL, "break_glass": ALL, "system": ALL}
    | dict.fromkeys(("priya", "arjun", "kabir"), LINES_OF_THEIR_RELEASED_PAYSLIPS),
    "app.payroll_anomalies": HR_AND_THE_SYSTEM,
    "app.bank_change_requests": {"nobody": NONE, "meera": ALL, "system": ALL}
    | dict.fromkeys(("priya", "arjun", "kabir", "break_glass"), THEIR_RECORD),
}

NEW_PAYSLIP: Final = (
    "INSERT INTO app.payslips (run_id, employee_id, period, employee_code, employee_name, title, "
    "grade, department_id, department_name, location_id, location_name, state, structure_id, "
    "structure_name, working_days, eligible_days, lop_days, paid_days, monthly_ctc, gross, "
    "deductions, net, employer, esi_eligible, tax, rules_version, created_at, updated_at, "
    "version) VALUES ({run}, {employee}, '2025-08', 'EMP-0000', 'Probe Person', 'Analyst', 'L2', "
    ":department, 'Probe', :location, 'Probe', 'KA', NULL, 'Probe', 22, 22, 0, 22, 1000, 1000, 0, "
    "1000, 0, false, '{{}}', 'probe', now(), now(), 1)"
)
NEW_LINE: Final = (
    "INSERT INTO app.payslip_lines (run_id, payslip_id, kind, code, label, amount, basis, "
    "sort_order, created_at, updated_at, version) VALUES ({run}, {payslip}, 'earning', 'HRA', "
    "'HRA', 1, '{{}}', 2, now(), now(), 1)"
)
NEW_ANOMALY: Final = (
    "INSERT INTO app.payroll_anomalies (run_id, employee_id, rule, severity, details, status, "
    "created_at, updated_at, version) VALUES ({run}, :priya_employee, 'missing_bank', 'high', "
    "'{{}}', 'open', now(), now(), 1)"
)
NEW_TOTALS: Final = (
    "INSERT INTO app.payroll_run_totals (run_id, employees, gross, deductions, net, employer, "
    "ctc, lop_days, by_department, by_component, rules_version, created_at) VALUES ({run}, 0, 0, "
    "0, 0, 0, 0, 0, '[]', '[]', 'probe', now())"
)
ACCEPT: Final = (
    "UPDATE app.payroll_anomalies SET status = 'accepted', note = 'Checked with the team', "
    "decided_by = :meera_user, decided_at = now() WHERE run_id = {run}"
)

# (statement, outcome for each of WHO): R = it changed a row, N = row-level security hid every
# row it matched, D = privileges or a policy refused it, F = a guard trigger refused it.
WRITES: Final = {
    "structures: add one": (
        "INSERT INTO app.salary_structures (name, basic_pct, hra_pct_of_basic, "
        "employer_pf_in_ctc, is_default, active, created_at, updated_at, version) "
        "VALUES ('Probe structure', 0.5, 0.4, true, false, true, now(), now(), 1)",
        "DDDRDDR",
    ),
    "structures: change one": (
        "UPDATE app.salary_structures SET version = version WHERE id = :structure",
        "NNNRNNR",
    ),
    "structures: delete one": (
        "DELETE FROM app.salary_structures WHERE id = :structure",
        "DDDDDDD",
    ),
    "runs: create one": (
        "INSERT INTO app.payroll_runs (period, fy, status, created_by, created_at, updated_at, "
        "version) VALUES ('2025-09', 'FY2025-26', 'draft', :meera_user, now(), now(), 1)",
        "DDDRDDR",
    ),
    # Every step of a run, and locking it, is the services' work in a system block.
    "runs: change a draft one": (
        "UPDATE app.payroll_runs SET version = version WHERE id = :draft_run",
        "NNNNNNR",
    ),
    "runs: change a finalized one": (
        "UPDATE app.payroll_runs SET version = version WHERE id = :finalized_run",
        "NNNNNNF",
    ),
    "runs: pay a finalized one": (
        "UPDATE app.payroll_runs SET status = 'paid', paid_by = :rohan_user, paid_at = now(), "
        "version = version + 1 WHERE id = :finalized_run",
        "NNNNNNR",
    ),
    "runs: change a paid one": (
        "UPDATE app.payroll_runs SET version = version WHERE id = :paid_run",
        "NNNNNNF",
    ),
    "runs: delete a draft one": ("DELETE FROM app.payroll_runs WHERE id = :draft_run", "DDDDDDD"),
    # Writers who cannot see the run (everyone but HR and the system, for an open run) are
    # refused by the guard, which fails closed; HR sees the run but may not write results.
    "totals: add an open run's": (NEW_TOTALS.format(run=":draft_run"), "FFFDFFR"),
    "totals: add a final run's": (NEW_TOTALS.format(run=":finalized_run"), "FFFFFFF"),
    "totals: change an open run's": (
        "UPDATE app.payroll_run_totals SET employees = employees WHERE run_id = :computed_run",
        "NNNNNNR",
    ),
    "totals: change a final run's": (
        "UPDATE app.payroll_run_totals SET employees = employees WHERE run_id = :finalized_run",
        "NNNNNNF",
    ),
    "totals: delete an open run's": (
        "DELETE FROM app.payroll_run_totals WHERE run_id = :computed_run",
        "NNNNNNR",
    ),
    "totals: delete a final run's": (
        "DELETE FROM app.payroll_run_totals WHERE run_id = :finalized_run",
        "NNNNNNF",
    ),
    "payslips: add one to an open run": (
        NEW_PAYSLIP.format(run=":draft_run", employee=":priya_employee"),
        "FFFDFFR",
    ),
    "payslips: add one to a final run": (
        NEW_PAYSLIP.format(run=":finalized_run", employee=":other_employee"),
        "FFFFFFF",
    ),
    "payslips: change Priya's of an open run": (
        "UPDATE app.payslips SET version = version WHERE run_id = :computed_run "
        "AND employee_id = :priya_employee",
        "NNNNNNR",
    ),
    "payslips: change Priya's of a final run": (
        "UPDATE app.payslips SET version = version WHERE run_id = :finalized_run "
        "AND employee_id = :priya_employee",
        "NNNNNNF",
    ),
    "payslips: delete Priya's of an open run": (
        "DELETE FROM app.payslips WHERE run_id = :computed_run AND employee_id = :priya_employee",
        "NNNNNNR",
    ),
    "payslips: delete Priya's of a final run": (
        "DELETE FROM app.payslips WHERE run_id = :finalized_run AND employee_id = :priya_employee",
        "NNNNNNF",
    ),
    "lines: add one to an open run's payslip": (
        NEW_LINE.format(run=":computed_run", payslip=":priya_open_payslip"),
        "FFFDFFR",
    ),
    "lines: add one to a final payslip": (
        NEW_LINE.format(run=":finalized_run", payslip=":priya_final_payslip"),
        "FFFFFFF",
    ),
    "lines: change an open run's": (
        "UPDATE app.payslip_lines SET amount = amount WHERE run_id = :computed_run",
        "NNNNNNR",
    ),
    "lines: change a final run's": (
        "UPDATE app.payslip_lines SET amount = amount WHERE run_id = :finalized_run",
        "NNNNNNF",
    ),
    "lines: delete an open run's": (
        "DELETE FROM app.payslip_lines WHERE run_id = :computed_run",
        "NNNNNNR",
    ),
    "lines: delete a final run's": (
        "DELETE FROM app.payslip_lines WHERE run_id = :finalized_run",
        "NNNNNNF",
    ),
    "anomalies: add one to an open run": (NEW_ANOMALY.format(run=":draft_run"), "FFFDFFR"),
    "anomalies: add one to a final run": (NEW_ANOMALY.format(run=":finalized_run"), "FFFFFFF"),
    "anomalies: accept an open run's": (ACCEPT.format(run=":computed_run"), "NNNNNNR"),
    "anomalies: accept a final run's": (ACCEPT.format(run=":finalized_run"), "NNNNNNF"),
    "anomalies: delete an open run's": (
        "DELETE FROM app.payroll_anomalies WHERE run_id = :computed_run",
        "NNNNNNR",
    ),
    "anomalies: delete a final run's": (
        "DELETE FROM app.payroll_anomalies WHERE run_id = :finalized_run",
        "NNNNNNF",
    ),
    # People file their own changes; HR decides them through the services.
    "bank changes: Arjun asks for one": (
        "INSERT INTO app.bank_change_requests (employee_id, account_masked, status, created_at, "
        "updated_at, version) VALUES (:arjun_employee, 'XXXXXXXX1111', 'pending', now(), now(), "
        "1)",
        "DDRDDDR",
    ),
    "bank changes: decide Priya's": (
        "UPDATE app.bank_change_requests SET status = 'approved', decided_at = now() "
        "WHERE id = :pending_change",
        "NNNNNNR",
    ),
    "bank changes: delete Priya's": (
        "DELETE FROM app.bank_change_requests WHERE id = :pending_change",
        "DDDDDDD",
    ),
}

# Every write to a final run's results, as the system would make it.
FINAL_RESULT_WRITES: Final = {
    "totals: insert": NEW_TOTALS.format(run=":run"),
    "totals: update": "UPDATE app.payroll_run_totals SET net = net WHERE run_id = :run",
    "totals: delete": "DELETE FROM app.payroll_run_totals WHERE run_id = :run",
    "payslips: insert": NEW_PAYSLIP.format(run=":run", employee=":other_employee"),
    "payslips: update": "UPDATE app.payslips SET net = net WHERE run_id = :run",
    "payslips: delete": "DELETE FROM app.payslips WHERE run_id = :run",
    "lines: insert": (
        "INSERT INTO app.payslip_lines (run_id, payslip_id, kind, code, label, amount, basis, "
        "sort_order, created_at, updated_at, version) SELECT run_id, id, 'earning', 'HRA', "
        "'HRA', 1, '{}', 2, now(), now(), 1 FROM app.payslips WHERE run_id = :run"
    ),
    "lines: update": "UPDATE app.payslip_lines SET amount = amount WHERE run_id = :run",
    "lines: delete": "DELETE FROM app.payslip_lines WHERE run_id = :run",
    "anomalies: insert": (
        "INSERT INTO app.payroll_anomalies (run_id, employee_id, rule, severity, details, "
        "status, created_at, updated_at, version) SELECT run_id, employee_id, 'missing_bank', "
        "'high', '{}', 'open', now(), now(), 1 FROM app.payslips WHERE run_id = :run"
    ),
    "anomalies: update": ACCEPT.format(run=":run"),
    "anomalies: delete": "DELETE FROM app.payroll_anomalies WHERE run_id = :run",
}
# Changes to a final run itself: (statement, the run it changes). A finalized run may only be
# paid; a paid run never changes; no final run is deleted.
FINAL_RUN_CHANGES: Final = {
    "pay a finalized run and change its rules version": (
        "UPDATE app.payroll_runs SET status = 'paid', paid_by = :rohan_user, paid_at = now(), "
        "rules_version = 'FY2025-26+ffffffffffff' WHERE id = :run",
        "finalized_run",
    ),
    "take a finalized run back to review": (
        "UPDATE app.payroll_runs SET status = 'in_review', finalized_by = NULL, "
        "finalized_at = NULL WHERE id = :run",
        "finalized_run",
    ),
    "record an error on a finalized run": (
        "UPDATE app.payroll_runs SET last_error = 'Probe' WHERE id = :run",
        "finalized_run",
    ),
    "change when a paid run was paid": (
        "UPDATE app.payroll_runs SET paid_at = now() WHERE id = :run",
        "paid_run",
    ),
    "take a paid run back to finalized": (
        "UPDATE app.payroll_runs SET status = 'finalized', paid_by = NULL, paid_at = NULL "
        "WHERE id = :run",
        "paid_run",
    ),
}
FINALIZE: Final = (
    "UPDATE app.payroll_runs SET status = 'finalized', submitted_by = :submitted, "
    "finalized_by = :finalized, finalized_at = now(), version = version + 1 WHERE id = :review_run"
)
# The run in review was computed by Meera: (who submitted it, who finalizes it).
NOT_FOUR_EYES: Final = {
    "the preparer submits and finalizes": (Persona.MEERA, Persona.MEERA),
    "the submitter finalizes": (Persona.ROHAN, Persona.ROHAN),
    "the preparer finalizes what another submitted": (Persona.ROHAN, Persona.MEERA),
}
PAYROLL_TABLES: Final = (
    "app.payslip_lines",
    "app.payslips",
    "app.payroll_anomalies",
    "app.payroll_run_totals",
    "app.payroll_runs",
)


@pytest.fixture(scope="module")
def payroll_company(
    admin_url: str, roles: Roles, company_template: Database
) -> Iterator[tuple[Database, PayrollRows]]:
    """A copy of the seeded company with a payroll run in each state."""
    copy = copy_database(admin_url, roles, company_template.name)
    rows = add_payroll_rows(copy.owner_url, persona_principals(copy.owner_url))
    yield copy, rows
    drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def secured(payroll_company: tuple[Database, PayrollRows]) -> Database:
    return payroll_company[0]


@pytest.fixture(scope="module")
def payroll(payroll_company: tuple[Database, PayrollRows]) -> PayrollRows:
    return payroll_company[1]


@pytest.fixture(scope="module")
def principals(secured: Database) -> dict[Persona, Principal]:
    return persona_principals(secured.owner_url)


@pytest.fixture(scope="module")
def contexts(principals: dict[Persona, Principal]) -> dict[str, RequestContext | None]:
    personas = {who: user_context(principals[persona]) for who, persona in PERSONAS.items()}
    return {"nobody": None, "system": system_context("test")} | personas


@pytest.fixture(scope="module")
def ids(
    secured: Database, payroll: PayrollRows, principals: dict[Persona, Principal]
) -> dict[str, Any]:
    priya = principals[Persona.PRIYA]
    ((department, location),) = fetch_all(
        secured.owner_url,
        "SELECT department_id, location_id FROM app.employees WHERE id = %s",
        (priya.employee_id,),
    )
    ((other,),) = fetch_all(
        secured.owner_url,
        "SELECT id FROM app.employees WHERE id <> ALL(%s) ORDER BY code LIMIT 1",
        ([principal.employee_id for principal in principals.values()],),
    )
    payslips = dict(
        fetch_all(
            secured.owner_url,
            "SELECT run_id, id FROM app.payslips WHERE employee_id = %s",
            (priya.employee_id,),
        )
    )
    return {
        "structure": payroll.structure,
        "paid_run": payroll.paid_run,
        "finalized_run": payroll.finalized_run,
        "review_run": payroll.review_run,
        "computed_run": payroll.computed_run,
        "draft_run": payroll.draft_run,
        "pending_change": payroll.pending_change,
        "priya_employee": priya.employee_id,
        "arjun_employee": principals[Persona.ARJUN].employee_id,
        "other_employee": other,
        "meera_user": principals[Persona.MEERA].user_id,
        "rohan_user": principals[Persona.ROHAN].user_id,
        "priya_open_payslip": payslips[payroll.computed_run],
        "priya_final_payslip": payslips[payroll.finalized_run],
        "department": department,
        "location": location,
    }


def expected_rows(owner_url: str, table: str, condition: str, principal: Principal | None) -> int:
    params = {
        "user": None if principal is None else principal.user_id,
        "employee": None if principal is None else principal.employee_id,
    }
    # The table and the condition are this module's constants.
    query = f"SELECT count(*) FROM {table} WHERE {condition}"  # noqa: S608
    with psycopg.connect(libpq_url(owner_url)) as conn:
        row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def principal_of(context: RequestContext | None) -> Principal | None:
    return None if context is None else context.principal


@pytest.mark.parametrize("table", list(READS))
async def test_each_context_reads_exactly_the_payroll_rows_its_policy_allows(
    secured: Database, contexts: dict[str, RequestContext | None], table: str
) -> None:
    async with one_connection(secured.app_url) as sessions:
        seen = {
            who: await visible_rows(
                sessions, contexts[who], table, break_glass=who == "break_glass"
            )
            for who in WHO
        }

    expected = {
        who: expected_rows(secured.owner_url, table, READS[table][who], principal_of(contexts[who]))
        for who in WHO
    }
    assert seen == expected
    # The module's rows make every policy matter: someone sees some rows, and nobody none.
    assert seen["system"] > 0
    assert seen["nobody"] == 0


@pytest.mark.parametrize("change", list(WRITES))
async def test_each_context_changes_exactly_the_payroll_rows_its_policy_allows(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    ids: dict[str, Any],
    change: str,
) -> None:
    statement, expected = WRITES[change]
    async with one_connection(secured.app_url) as sessions:
        outcomes = [
            await attempt(sessions, contexts[who], statement, ids, break_glass=who == "break_glass")
            for who in WHO
        ]

    assert dict(zip(WHO, outcomes, strict=True)) == dict(zip(WHO, expected, strict=True))
    assert set(expected) <= {CHANGED, UNCHANGED, REFUSED, GUARDED}


async def test_an_employee_sees_only_their_own_payslips_and_only_of_final_runs(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    payroll: PayrollRows,
    ids: dict[str, Any],
) -> None:
    runs = [
        payroll.paid_run,
        payroll.finalized_run,
        payroll.review_run,
        payroll.computed_run,
        payroll.draft_run,
    ]
    async with one_connection(secured.app_url) as sessions:
        async with transaction(sessions, contexts["priya"]) as session:
            own = (
                await session.execute(
                    text("SELECT employee_id, run_id FROM app.payslips WHERE run_id = ANY(:runs)"),
                    {"runs": runs},
                )
            ).all()
        # Arjun manages Priya, and still never sees Priya's pay.
        async with transaction(sessions, contexts["arjun"]) as session:
            reports_pay = await session.scalar(
                text(
                    "SELECT (SELECT count(*) FROM app.payslips WHERE employee_id = :priya) "
                    "+ (SELECT count(*) FROM app.compensations WHERE employee_id = :priya)"
                ),
                {"priya": ids["priya_employee"]},
            )

    priya = ids["priya_employee"]
    assert sorted(own) == sorted([(priya, payroll.paid_run), (priya, payroll.finalized_run)])
    assert reports_pay == 0


@pytest.mark.parametrize("run", ["finalized_run", "paid_run"])
@pytest.mark.parametrize("write", list(FINAL_RESULT_WRITES))
async def test_a_final_runs_results_never_change_not_even_for_the_system_or_the_owner(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    ids: dict[str, Any],
    write: str,
    run: str,
) -> None:
    params = ids | {"run": ids[run]}
    statement = FINAL_RESULT_WRITES[write]
    async with one_connection(secured.app_url) as sessions:
        as_system = await attempt(sessions, contexts["system"], statement, params)

    assert as_system == GUARDED
    assert await owner_attempt(secured.owner_url, statement, params) == RECORD_FINAL


async def test_a_finalized_run_may_still_be_marked_paid(
    secured: Database, contexts: dict[str, RequestContext | None], ids: dict[str, Any]
) -> None:
    statement = (
        "UPDATE app.payroll_runs SET status = 'paid', paid_by = :rohan_user, paid_at = now(), "
        "updated_at = now(), version = version + 1 WHERE id = :run"
    )
    params = ids | {"run": ids["finalized_run"]}
    async with one_connection(secured.app_url) as sessions:
        as_system = await attempt(sessions, contexts["system"], statement, params)

    assert as_system == CHANGED
    assert await owner_attempt(secured.owner_url, statement, params) is None


@pytest.mark.parametrize("change", list(FINAL_RUN_CHANGES))
async def test_a_final_run_changes_only_from_finalized_to_paid(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    ids: dict[str, Any],
    change: str,
) -> None:
    statement, run = FINAL_RUN_CHANGES[change]
    params = ids | {"run": ids[run]}
    async with one_connection(secured.app_url) as sessions:
        as_system = await attempt(sessions, contexts["system"], statement, params)

    assert as_system == GUARDED
    assert await owner_attempt(secured.owner_url, statement, params) == RECORD_FINAL


@pytest.mark.parametrize("run", ["finalized_run", "paid_run"])
async def test_no_final_run_can_be_deleted(
    secured: Database, contexts: dict[str, RequestContext | None], ids: dict[str, Any], run: str
) -> None:
    statement = "DELETE FROM app.payroll_runs WHERE id = :run"
    params = {"run": ids[run]}
    async with one_connection(secured.app_url) as sessions:
        as_system = await attempt(sessions, contexts["system"], statement, params)

    # The app role may not delete runs at all; the owner is held by the guard.
    assert as_system == REFUSED
    assert await owner_attempt(secured.owner_url, statement, params) == RECORD_FINAL
    assert await owner_attempt(secured.owner_url, statement, {"run": ids["draft_run"]}) is None


async def test_only_the_owner_may_truncate_payroll_which_a_reseed_does(
    secured: Database, contexts: dict[str, RequestContext | None]
) -> None:
    truncate = f"TRUNCATE {', '.join(PAYROLL_TABLES)}"
    async with one_connection(secured.app_url) as sessions:
        as_system = await attempt(sessions, contexts["system"], truncate, {})

    assert as_system == REFUSED
    # TRUNCATE fires no row trigger, so the owner can clear final runs.
    assert await owner_attempt(secured.owner_url, truncate, {}) is None


@pytest.mark.parametrize("case", list(NOT_FOUR_EYES))
async def test_the_finalizer_never_computed_or_submitted_the_run(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[Persona, Principal],
    ids: dict[str, Any],
    case: str,
) -> None:
    submitted, finalized = NOT_FOUR_EYES[case]
    params = ids | {
        "submitted": principals[submitted].user_id,
        "finalized": principals[finalized].user_id,
    }
    async with one_connection(secured.app_url) as sessions:
        with pytest.raises(IntegrityError) as raised:
            await attempt(sessions, contexts["system"], FINALIZE, params)

    assert violated_constraint(raised.value) == "ck_payroll_runs_four_eyes"
    assert await owner_attempt(secured.owner_url, FINALIZE, params) == CHECK_VIOLATION


async def test_another_hr_user_may_finalize_the_run(
    secured: Database,
    contexts: dict[str, RequestContext | None],
    principals: dict[Persona, Principal],
    ids: dict[str, Any],
) -> None:
    params = ids | {
        "submitted": principals[Persona.MEERA].user_id,
        "finalized": principals[Persona.ROHAN].user_id,
    }
    async with one_connection(secured.app_url) as sessions:
        as_system = await attempt(sessions, contexts["system"], FINALIZE, params)

    assert as_system == CHANGED


async def test_only_the_system_can_lock_a_run(
    secured: Database, contexts: dict[str, RequestContext | None], ids: dict[str, Any]
) -> None:
    lock = text("SELECT id FROM app.payroll_runs WHERE id = :run FOR UPDATE")
    locked = {}
    async with one_connection(secured.app_url) as sessions:
        for who in ("meera", "system"):
            async with transaction(sessions, contexts[who]) as session:
                locked[who] = (await session.execute(lock, {"run": ids["draft_run"]})).all()

    # HR reads the run but may not lock it: the services lock runs in a system block.
    assert locked == {"meera": [], "system": [(ids["draft_run"],)]}


async def test_a_line_always_belongs_to_its_payslips_run(
    secured: Database, contexts: dict[str, RequestContext | None], ids: dict[str, Any]
) -> None:
    # The draft run is open, so the guard lets the line through; the reference does not.
    statement = NEW_LINE.format(run=":draft_run", payslip=":priya_open_payslip")
    async with one_connection(secured.app_url) as sessions:
        with pytest.raises(IntegrityError) as raised:
            await attempt(sessions, contexts["system"], statement, ids)

    assert violated_constraint(raised.value) == "fk_payslip_lines_payslip_id_run_id_payslips"


def test_the_rows_cover_every_state_of_a_run(secured: Database, payroll: PayrollRows) -> None:
    states = dict(
        fetch_all(
            secured.owner_url,
            "SELECT id, status FROM app.payroll_runs WHERE id = ANY(%s)",
            (
                [
                    payroll.paid_run,
                    payroll.finalized_run,
                    payroll.review_run,
                    payroll.computed_run,
                    payroll.draft_run,
                ],
            ),
        )
    )

    assert states == {
        payroll.paid_run: "paid",
        payroll.finalized_run: "finalized",
        payroll.review_run: "in_review",
        payroll.computed_run: "computed",
        payroll.draft_run: "draft",
    }
