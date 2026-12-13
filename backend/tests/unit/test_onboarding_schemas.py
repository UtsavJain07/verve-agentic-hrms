"""Onboarding's bodies and routes: what they accept and refuse, and the names the client uses."""

from typing import Any, Final

import pytest
from fastapi import FastAPI
from pydantic import BaseModel, ValidationError

from verve.modules.onboarding.models import ChecklistKind, OwnerRole, TaskAction
from verve.modules.onboarding.schemas import (
    ChecklistTemplateCreate,
    ChecklistTemplateUpdate,
    HireRequest,
    TaskComplete,
    TaskSkip,
    TemplateTaskCreate,
    TemplateTaskUpdate,
)

# The web client's type aliases use these names.
SCHEMAS: Final = {
    "Checklist",
    "ChecklistCard",
    "ChecklistKind",
    "ChecklistStatus",
    "ChecklistTask",
    "ChecklistTemplate",
    "ChecklistTemplateCreate",
    "ChecklistTemplateUpdate",
    "HirePreview",
    "HireRequest",
    "HireResult",
    "OwnerRole",
    "TaskAction",
    "TaskComplete",
    "TaskSkip",
    "TaskStatus",
    "TemplateTask",
    "TemplateTaskCreate",
    "TemplateTaskUpdate",
}
# (method, path) -> operation id: the client's function names.
OPERATIONS: Final = {
    ("get", "/api/v1/onboarding/checklists"): "list_checklists",
    ("get", "/api/v1/onboarding/checklists/{checklist_id}"): "get_checklist",
    ("get", "/api/v1/onboarding/tasks"): "list_my_tasks",
    ("post", "/api/v1/onboarding/tasks/{task_id}/complete"): "complete_task",
    ("post", "/api/v1/onboarding/tasks/{task_id}/reopen"): "reopen_task",
    ("post", "/api/v1/onboarding/tasks/{task_id}/skip"): "skip_task",
    ("get", "/api/v1/onboarding/templates"): "list_checklist_templates",
    ("post", "/api/v1/onboarding/templates"): "create_checklist_template",
    ("patch", "/api/v1/onboarding/templates/{template_id}"): "update_checklist_template",
    ("post", "/api/v1/onboarding/templates/{template_id}/tasks"): "add_template_task",
    ("patch", "/api/v1/onboarding/template-tasks/{template_task_id}"): "update_template_task",
    ("delete", "/api/v1/onboarding/template-tasks/{template_task_id}"): "remove_template_task",
    ("get", "/api/v1/recruiting/applications/{application_id}/hire-preview"): "preview_hire",
    ("post", "/api/v1/recruiting/applications/{application_id}/hire"): "hire_candidate",
}
NEW_TASK: Final = {"title": "Laptop and badge", "owner_role": "it", "due_offset_days": -1}


def refused(model: type[BaseModel], values: dict[str, Any]) -> list[tuple[str, ...]]:
    """Return where `model` refuses `values`, as the fields' locations."""
    with pytest.raises(ValidationError) as caught:
        model.model_validate(values)
    return [tuple(map(str, error["loc"])) for error in caught.value.errors()]


def test_the_client_finds_every_onboarding_schema_by_its_fixed_name(app: FastAPI) -> None:
    assert set(app.openapi()["components"]["schemas"]) >= SCHEMAS


def test_every_onboarding_route_has_its_fixed_method_path_and_name(app: FastAPI) -> None:
    paths = app.openapi()["paths"]
    names = set(OPERATIONS.values())

    found = {
        (method, path): operation["operationId"]
        for path, item in paths.items()
        for method, operation in item.items()
        if operation["operationId"] in names
    }

    assert found == OPERATIONS
    assert all("security" in paths[path][method] for method, path in OPERATIONS)


def test_a_new_template_covers_every_department_and_type_unless_it_names_one() -> None:
    template = ChecklistTemplateCreate.model_validate({"kind": "onboarding", "name": "  Joiners "})

    assert template.kind is ChecklistKind.ONBOARDING
    assert template.name == "Joiners"
    assert (template.department_id, template.employment_type) == (None, None)


@pytest.mark.parametrize("name", ["ab", "x" * 81, "   "])
def test_template_names_are_three_to_eighty_characters(name: str) -> None:
    assert refused(ChecklistTemplateCreate, {"kind": "offboarding", "name": name}) == [("name",)]


@pytest.mark.parametrize("field", ["name", "active"])
def test_template_updates_refuse_null(field: str) -> None:
    assert refused(ChecklistTemplateUpdate, {field: None})


def test_template_updates_change_only_what_they_send() -> None:
    update = ChecklistTemplateUpdate.model_validate({"active": False})

    assert update.model_fields_set == {"active"}


def test_a_new_template_task_needs_a_title_an_owner_and_an_offset() -> None:
    task = TemplateTaskCreate.model_validate(NEW_TASK)

    assert (task.owner_role, task.due_offset_days) == (OwnerRole.IT, -1)
    assert (task.description, task.action, task.sort_order) == (None, None, None)
    assert sorted(refused(TemplateTaskCreate, {})) == [
        ("due_offset_days",),
        ("owner_role",),
        ("title",),
    ]


def test_a_template_task_may_revoke_access() -> None:
    task = TemplateTaskCreate.model_validate(NEW_TASK | {"action": "revoke_access"})

    assert task.action is TaskAction.REVOKE_ACCESS


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", "ab"),
        ("title", "x" * 121),
        ("description", "x" * 1001),
        ("owner_role", "it_team"),
        ("action", "delete_account"),
        ("sort_order", -1),
        ("sort_order", 32768),
    ],
)
def test_template_tasks_refuse_values_out_of_bounds(field: str, value: object) -> None:
    assert refused(TemplateTaskCreate, NEW_TASK | {field: value}) == [(field,)]


@pytest.mark.parametrize("field", ["title", "owner_role", "due_offset_days", "sort_order"])
def test_template_task_updates_refuse_null_for_required_fields(field: str) -> None:
    assert refused(TemplateTaskUpdate, {field: None})


def test_template_task_updates_may_clear_the_description_and_the_action() -> None:
    update = TemplateTaskUpdate.model_validate({"description": None, "action": None})

    assert update.model_fields_set == {"description", "action"}


def test_completing_a_task_needs_no_note() -> None:
    assert TaskComplete.model_validate({}).note is None
    assert TaskComplete.model_validate({"note": " Done on day one. "}).note == "Done on day one."


@pytest.mark.parametrize("values", [{}, {"note": "   "}, {"note": "x" * 501}])
def test_skipping_a_task_needs_a_note_of_up_to_500_characters(values: dict[str, str]) -> None:
    assert refused(TaskSkip, values) == [("note",)]


def test_a_hire_trims_and_lower_cases_the_work_email() -> None:
    hire = HireRequest.model_validate({"work_email": " Asha.Rao@Example.com "})

    assert hire.work_email == "asha.rao@example.com"


def test_a_hire_refuses_a_malformed_work_email() -> None:
    assert refused(HireRequest, {"work_email": "asha.rao"}) == [("work_email",)]
