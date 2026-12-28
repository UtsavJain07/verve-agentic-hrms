"""Who holds the load test's personal access tokens.

Ten `hr.read` tokens go to at least five managers, HR people or admins, at most two each, taken in
turn from each role by employee code; the personas and employees never hold one.
"""

import stat
import uuid
from collections import Counter
from pathlib import Path

import pytest

from verve import cli
from verve.core.security import Role
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.ops.load_tokens import LoadTokensError, Person, pick_holders


def person(code: str, role: Role, email: str | None = None) -> Person:
    return Person(
        user_id=uuid.uuid4(),
        email=email or f"{code.lower()}@example.com",
        role=role,
        employee_id=uuid.uuid4(),
        code=code,
        manager_id=None,
        is_manager=role is Role.MANAGER,
    )


def company() -> list[Person]:
    managers = [person(f"E{n:03}", Role.MANAGER) for n in (7, 3, 5, 9)]
    hr = [person(f"E{n:03}", Role.HR) for n in (12, 11)]
    admins = [person("E020", Role.ADMIN)]
    employees = [person(f"E{n:03}", Role.EMPLOYEE) for n in range(30, 40)]
    personas = [
        person(f"E{n:03}", role, email)
        for n, role, email in zip(
            range(1, 3), (Role.HR, Role.MANAGER), PERSONA_EMAILS.values(), strict=False
        )
    ]
    return [*employees, *managers, *personas, *hr, *admins]


def codes(holders: list[Person]) -> list[str | None]:
    return [holder.code for holder in holders]


def test_ten_tokens_go_to_five_people_two_each_in_turn_by_role() -> None:
    holders = pick_holders(company(), 10)

    assert codes(holders) == ["E003", "E011", "E020", "E005", "E012"] * 2
    assert set(Counter(holder.user_id for holder in holders).values()) == {2}


def test_the_personas_and_employees_hold_none() -> None:
    holders = pick_holders(company(), 14)

    emails = {holder.email for holder in holders}
    assert not emails & set(PERSONA_EMAILS.values())
    assert {holder.role for holder in holders} <= {Role.MANAGER, Role.HR, Role.ADMIN}
    assert max(Counter(holder.user_id for holder in holders).values()) == 2


@pytest.mark.parametrize(("pats", "people"), [(0, 0), (1, 1), (3, 3), (5, 5), (11, 6)])
def test_fewer_tokens_need_fewer_people_at_most_two_each(pats: int, people: int) -> None:
    holders = pick_holders(company(), pats)

    assert len(holders) == pats
    assert len({holder.user_id for holder in holders}) == people


def test_too_few_people_who_can_hold_a_token_is_refused() -> None:
    with pytest.raises(LoadTokensError, match="need 8 managers, HR people or admins"):
        pick_holders(company(), 15)


def test_the_tokens_file_is_left_readable_by_its_owner_only_even_if_it_existed(
    tmp_path: Path,
) -> None:
    out = tmp_path / "tokens.json"
    out.write_text("stale")
    out.chmod(0o644)

    cli._write_private(out, '{"format": 1}')

    assert out.read_text() == '{"format": 1}'
    assert stat.S_IMODE(out.stat().st_mode) == cli.OWNER_ONLY == 0o600
