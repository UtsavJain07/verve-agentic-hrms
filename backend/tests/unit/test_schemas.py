"""Request and response bodies: what they accept, what they refuse, and how they serialise."""

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from verve.core.schemas import MAX_EMAIL_LENGTH, Email, Instant, format_instant
from verve.core.security import Role
from verve.modules.identity.schemas import (
    MAX_PASSWORD_LENGTH,
    MAX_TOKEN_LENGTH,
    MIN_PASSWORD_LENGTH,
    AdminUserUpdate,
    LoginRequest,
    PasswordChange,
    RefreshRequest,
)
from verve.modules.org.schemas import (
    MAX_SKILLS,
    Address,
    Compensation,
    DepartmentCreate,
    DepartmentUpdate,
    EmergencyContact,
    EmployeeCreate,
    EmployeeUpdate,
    ExitRequest,
    LocationCreate,
    PrivateSelfUpdate,
    Transfer,
)

IST = timezone(timedelta(hours=5, minutes=30))
EMAIL = TypeAdapter(Email)
ADDRESS = {
    "line1": "14/17, Sodhi Chowk",
    "line2": None,
    "city": "Bengaluru",
    "state": "Karnataka",
    "postal_code": "560001",
    "country": "India",
}


class Event(BaseModel):
    at: Instant


def refused(model: type[BaseModel], values: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as excinfo:
        model.model_validate(values)
    return str(excinfo.value)


@pytest.mark.parametrize(
    ("instant", "text"),
    [
        (datetime(2026, 10, 26, 4, 30, tzinfo=UTC), "2026-10-26T04:30:00.000Z"),
        (datetime(2026, 10, 26, 10, 0, tzinfo=IST), "2026-10-26T04:30:00.000Z"),
        (datetime(2026, 10, 26, 4, 30, 0, 123_999, tzinfo=UTC), "2026-10-26T04:30:00.123Z"),
    ],
)
def test_instants_are_sent_in_utc_with_milliseconds(instant: datetime, text: str) -> None:
    assert format_instant(instant) == text
    assert Event(at=instant).model_dump(mode="json") == {"at": text}


def test_instants_stay_datetimes_in_python_and_are_documented_as_date_times() -> None:
    instant = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)

    assert Event(at=instant).model_dump() == {"at": instant}
    schema = Event.model_json_schema(mode="serialization")["properties"]["at"]
    assert (schema["type"], schema["format"]) == ("string", "date-time")


@pytest.mark.parametrize(
    ("text", "email"),
    [
        ("priya.nair@example.com", "priya.nair@example.com"),
        ("  Priya.Nair@Example.COM ", "priya.nair@example.com"),
        ("a+tag@sub.example.com", "a+tag@sub.example.com"),
    ],
)
def test_emails_are_trimmed_and_lower_cased(text: str, email: str) -> None:
    assert EMAIL.validate_python(text) == email


@pytest.mark.parametrize(
    "text",
    [
        "",
        "priya",
        "priya@",
        "@example.com",
        "priya@example",
        "priya nair@example.com",
        "a@@b.co",
        "priya\x00@example.com",
        "priya@exam\x1bple.com",
        "priya@example.com\x7f",
    ],
)
def test_malformed_emails_are_refused(text: str) -> None:
    with pytest.raises(ValidationError):
        EMAIL.validate_python(text)


def test_emails_may_be_as_long_as_the_standard_allows() -> None:
    domain = "@example.com"
    longest = "a" * (MAX_EMAIL_LENGTH - len(domain)) + domain

    assert EMAIL.validate_python(longest) == longest
    with pytest.raises(ValidationError):
        EMAIL.validate_python("a" + longest)


@pytest.mark.parametrize("length", [MIN_PASSWORD_LENGTH, MAX_PASSWORD_LENGTH])
def test_new_passwords_of_allowed_length_are_accepted(length: int) -> None:
    change = PasswordChange.model_validate({"new_password": "p" * length})

    assert change.current_password is None
    assert len(change.new_password) == length


@pytest.mark.parametrize("length", [0, MIN_PASSWORD_LENGTH - 1, MAX_PASSWORD_LENGTH + 1])
def test_new_passwords_of_other_lengths_are_refused(length: int) -> None:
    assert "new_password" in refused(PasswordChange, {"new_password": "p" * length})


def test_new_passwords_count_characters_and_keep_spaces() -> None:
    passphrase = " ünïcödé pässphrase "

    change = PasswordChange.model_validate({"new_password": passphrase})

    assert change.new_password == passphrase


@pytest.mark.parametrize("current", ["", "p" * (MAX_PASSWORD_LENGTH + 1)])
def test_the_current_password_must_be_a_typed_password(current: str) -> None:
    values = {"current_password": current, "new_password": "p" * MIN_PASSWORD_LENGTH}

    assert "current_password" in refused(PasswordChange, values)


def test_sign_in_accepts_any_typed_password_and_trims_the_email() -> None:
    login = LoginRequest.model_validate({"email": " Priya.Nair@example.com ", "password": "x"})

    # Case is left to the database, whose email column ignores it.
    assert login.email == "Priya.Nair@example.com"
    assert login.password == "x"


@pytest.mark.parametrize(
    "values",
    [
        {"email": "", "password": "x"},
        {"email": "priya.nair@example.com", "password": ""},
        {"email": "priya.nair@example.com", "password": "p" * (MAX_PASSWORD_LENGTH + 1)},
        {"email": "a" * 255, "password": "x"},
    ],
)
def test_sign_in_refuses_empty_or_oversized_fields(values: dict[str, str]) -> None:
    refused(LoginRequest, values)


@pytest.mark.parametrize("token", ["", "t" * (MAX_TOKEN_LENGTH + 1)])
def test_refresh_tokens_must_be_present_and_bounded(token: str) -> None:
    assert "refresh_token" in refused(RefreshRequest, {"refresh_token": token})


def test_admin_updates_change_only_what_they_send() -> None:
    update = AdminUserUpdate.model_validate({"is_active": False})

    assert update.model_fields_set == {"is_active"}
    assert update.role is None
    assert AdminUserUpdate.model_validate({"role": "hr"}).role is Role.HR


@pytest.mark.parametrize("field", ["role", "is_active"])
def test_admin_updates_refuse_null(field: str) -> None:
    assert f"{field} cannot be null" in refused(AdminUserUpdate, {field: None})


def test_employee_updates_refuse_null_for_required_fields() -> None:
    for field in ("first_name", "last_name", "title", "grade", "skills", "work_email"):
        assert f"{field} cannot be null" in refused(EmployeeUpdate, {field: None})


def test_employee_updates_may_clear_the_preferred_name() -> None:
    update = EmployeeUpdate.model_validate({"preferred_name": None})

    assert update.model_fields_set == {"preferred_name"}
    assert update.preferred_name is None


def test_employee_updates_trim_text_and_normalise_the_email() -> None:
    update = EmployeeUpdate.model_validate(
        {"title": "  Staff Engineer ", "work_email": " Priya.Nair@Example.com", "skills": [" Go "]}
    )

    assert (update.title, update.work_email, update.skills) == (
        "Staff Engineer",
        "priya.nair@example.com",
        ["Go"],
    )


@pytest.mark.parametrize(
    "skills",
    [["s"] * (MAX_SKILLS + 1), ["s" * 51], [""], ["   "]],
    ids=["too-many", "too-long", "empty", "blank"],
)
def test_skills_are_bounded(skills: list[str]) -> None:
    assert "skills" in refused(EmployeeUpdate, {"skills": skills})
    assert EmployeeUpdate.model_validate({"skills": ["s"] * MAX_SKILLS}).skills is not None


def test_new_hires_get_defaults_for_what_they_leave_out() -> None:
    hire = EmployeeCreate.model_validate(
        {
            "first_name": "Asha",
            "last_name": "Rao",
            "work_email": "Asha.Rao@Example.com",
            "title": "Analyst",
            "grade": "L2",
            "department_id": str(uuid.uuid4()),
            "location_id": str(uuid.uuid4()),
            "employment_type": "full_time",
            "join_date": "2026-10-26",
        }
    )

    assert hire.work_email == "asha.rao@example.com"
    assert (hire.skills, hire.create_user, hire.role) == ([], True, Role.EMPLOYEE)
    assert (hire.manager_id, hire.preferred_name) == (None, None)


def test_addresses_need_every_line_but_the_second() -> None:
    assert Address.model_validate(ADDRESS).line2 is None
    for field in ADDRESS:
        values = {key: value for key, value in ADDRESS.items() if key != field}
        assert field in refused(Address, values)


@pytest.mark.parametrize("postal_code", ["56", "1" * 13, "   "])
def test_postal_codes_are_bounded(postal_code: str) -> None:
    assert "postal_code" in refused(Address, ADDRESS | {"postal_code": postal_code})


@pytest.mark.parametrize("phone", ["+91 55003 43244", "+91-98450-12345", "080 2345 6789"])
def test_phone_numbers_in_common_shapes_are_accepted(phone: str) -> None:
    contact = EmergencyContact.model_validate(
        {"name": "Anil Rao", "relationship": "parent", "phone": f" {phone} "}
    )

    assert contact.phone == phone


@pytest.mark.parametrize("phone", ["12345", "call me", "+91 55003 43244 ext 5", "+" + "1" * 30])
def test_other_phone_numbers_are_refused(phone: str) -> None:
    values = {"name": "Anil Rao", "relationship": "parent", "phone": phone}

    assert "phone" in refused(EmergencyContact, values)


def test_emergency_contacts_need_every_field() -> None:
    assert "relationship" in refused(EmergencyContact, {"name": "Anil Rao", "phone": "+91 55003"})


def test_private_updates_may_clear_any_field() -> None:
    update = PrivateSelfUpdate.model_validate({"phone": None, "address": None, "emergency": None})

    assert update.model_fields_set == {"phone", "address", "emergency"}


def test_pay_is_sent_as_a_decimal_string() -> None:
    revision = Compensation(
        id=uuid.uuid4(),
        effective_from=date(2026, 4, 1),
        annual_ctc=Decimal("1405000.00"),
        currency="INR",
        reason="Annual revision",
    )

    assert revision.model_dump(mode="json")["annual_ctc"] == "1405000.00"
    schema = Compensation.model_json_schema(mode="serialization")["properties"]["annual_ctc"]
    assert schema["type"] == "string"


@pytest.mark.parametrize("model", [Transfer, ExitRequest])
def test_job_changes_need_a_reason_of_reasonable_length(model: type[BaseModel]) -> None:
    day = "2026-10-26"
    values = {"effective_from": day, "exit_date": day}
    fields = model.model_fields

    def body(reason: str) -> dict[str, str]:
        return {key: value for key, value in values.items() if key in fields} | {"reason": reason}

    assert model.model_validate(body("  Restructuring ")).model_dump()["reason"] == "Restructuring"
    assert model.model_validate(body("r" * 500)) is not None
    for reason in ("", "   ", "r" * 501):
        assert "reason" in refused(model, body(reason))


def test_a_transfer_changes_only_what_it_names() -> None:
    transfer = Transfer.model_validate({"effective_from": "2026-10-26", "reason": "Reorg"})

    assert transfer.model_fields_set == {"effective_from", "reason"}


@pytest.mark.parametrize(("code", "stored"), [("ENG", "ENG"), (" eng ", "ENG"), ("Q1", "Q1")])
def test_department_codes_are_upper_case(code: str, stored: str) -> None:
    department = DepartmentCreate.model_validate({"name": "Engineering", "code": code, "hue": 3})

    assert department.code == stored


@pytest.mark.parametrize("code", ["E", "1AB", "ENG-1", "ABCDEFGHIJK", "", 123, None])
def test_malformed_department_codes_are_refused(code: object) -> None:
    assert "code" in refused(DepartmentCreate, {"name": "Engineering", "code": code, "hue": 3})


@pytest.mark.parametrize(("hue", "valid"), [(-1, False), (0, True), (7, True), (8, False)])
def test_department_hues_are_palette_indexes(hue: int, valid: bool) -> None:
    values = {"name": "Engineering", "code": "ENG", "hue": hue}

    if valid:
        assert DepartmentCreate.model_validate(values).hue == hue
    else:
        assert "hue" in refused(DepartmentCreate, values)


def test_department_updates_may_clear_only_the_parent_and_the_head() -> None:
    cleared = DepartmentUpdate.model_validate({"parent_id": None, "head_employee_id": None})

    assert cleared.model_fields_set == {"parent_id", "head_employee_id"}
    for field in ("name", "hue"):
        assert f"{field} cannot be null" in refused(DepartmentUpdate, {field: None})


@pytest.mark.parametrize("timezone_name", ["Asia/Kolkata", "UTC", "America/Sao_Paulo"])
def test_offices_accept_iana_time_zones(timezone_name: str) -> None:
    office = LocationCreate.model_validate(
        {"name": "Pune Office", "city": "Pune", "state_code": "MH", "timezone": timezone_name}
    )

    assert office.timezone == timezone_name


@pytest.mark.parametrize(
    "timezone_name",
    ["", "Mars/Olympus_Mons", "asia/kolkata", "Asia", "../etc/passwd", "/etc/localtime", "IST"],
)
def test_offices_refuse_anything_else_as_a_time_zone(timezone_name: str) -> None:
    values = {"name": "Pune Office", "city": "Pune", "state_code": "MH", "timezone": timezone_name}

    assert "must be an IANA time zone" in refused(LocationCreate, values)


@pytest.mark.parametrize("state_code", ["mh", "MAH", "M"])
def test_offices_need_a_two_letter_state_code(state_code: str) -> None:
    values = {"name": "Pune Office", "city": "Pune", "state_code": state_code, "timezone": "UTC"}

    assert "state_code" in refused(LocationCreate, values)
