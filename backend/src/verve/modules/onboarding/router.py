"""Routes of onboarding (`/onboarding`): checklists, their tasks and the templates.

Every route needs a signed-in user. Row-level security decides which checklists a caller sees:
their own, those of the people below them in the reporting line, and every one for HR and admins.
A task is completed or reopened by its assignee or its group, and by HR and admins; anyone else
gets 403 `not-your-task`. Templates need `employee.write` (HR and admins). Creates accept an
`Idempotency-Key`; edits and transitions need `If-Match` with the `ETag` that was read.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.onboarding import board, tasks, templates
from verve.modules.onboarding.board import ChecklistFilters
from verve.modules.onboarding.models import ChecklistKind, ChecklistStatus, TaskStatus
from verve.modules.onboarding.schemas import (
    Checklist,
    ChecklistCard,
    ChecklistTask,
    ChecklistTemplate,
    ChecklistTemplateCreate,
    ChecklistTemplateUpdate,
    TaskAssignee,
    TaskComplete,
    TaskSkip,
    TemplateTask,
    TemplateTaskCreate,
    TemplateTaskUpdate,
)

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

Editor = Annotated[Principal, require(Permission.EMPLOYEE_WRITE)]


@router.get("/checklists", name="list_checklists")
async def list_checklists(
    principal: CurrentPrincipal,
    session: SessionDep,
    kind: ChecklistKind | None = None,
    status: Annotated[
        ChecklistStatus | None, Query(description="Without it, only active checklists.")
    ] = None,
    department_id: Annotated[
        uuid.UUID | None, Query(description="Only the people of this department.")
    ] = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[ChecklistCard]:
    """List the checklists you may see, earliest anchor date first: the onboarding board."""
    filters = ChecklistFilters(kind=kind, status=status, department_id=department_id)
    items, next_cursor = await board.list_checklists(
        session, principal, filters, cursor=cursor, limit=limit
    )
    return Page[ChecklistCard](items=items, next_cursor=next_cursor)


@router.get("/checklists/{checklist_id}", name="get_checklist")
async def get_checklist(
    checklist_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> Checklist:
    """Return a checklist with its tasks and what you may do with each, with its `ETag`."""
    checklist = await board.get_checklist(session, principal, checklist_id)
    set_etag(response, checklist.version)
    return checklist


@router.get("/tasks", name="list_my_tasks")
async def list_my_tasks(
    principal: CurrentPrincipal,
    session: SessionDep,
    _assignee: Annotated[TaskAssignee, Query(alias="assignee")] = "me",
    status: Annotated[TaskStatus, Query(description="Open tasks without it.")] = TaskStatus.OPEN,
) -> list[ChecklistTask]:
    """List your tasks, earliest due date first, with those of the groups you belong to."""
    return await board.list_my_tasks(session, principal, status=status)


@router.post("/tasks/{task_id}/complete", name="complete_task")
async def complete_task(
    task_id: uuid.UUID,
    body: TaskComplete,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> ChecklistTask:
    """Mark an open task done; needs `If-Match`.

    The last open task closed completes the checklist. Tasks the system completes itself, such as
    turning a leaver's sign-in off, are refused (409 `task-state`).
    """
    task = await tasks.complete_task(session, principal, task_id, body, if_match)
    set_etag(response, task.version)
    return task


@router.post("/tasks/{task_id}/reopen", name="reopen_task")
async def reopen_task(
    task_id: uuid.UUID,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> ChecklistTask:
    """Open a done or skipped task again; its checklist becomes active again. Needs `If-Match`."""
    task = await tasks.reopen_task(session, principal, task_id, if_match)
    set_etag(response, task.version)
    return task


@router.post("/tasks/{task_id}/skip", name="skip_task")
async def skip_task(
    task_id: uuid.UUID,
    body: TaskSkip,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> ChecklistTask:
    """Skip an open task that does not apply, with a note (HR and admins); needs `If-Match`."""
    task = await tasks.skip_task(session, principal, task_id, body, if_match)
    set_etag(response, task.version)
    return task


@router.get("/templates", name="list_checklist_templates")
async def list_checklist_templates(_editor: Editor, session: SessionDep) -> list[ChecklistTemplate]:
    """List every checklist template with its tasks, active or not (HR and admins)."""
    return await templates.list_templates(session)


@router.post(
    "/templates",
    name="create_checklist_template",
    status_code=HTTPStatus.CREATED,
    response_model=ChecklistTemplate,
)
async def create_checklist_template(
    body: ChecklistTemplateCreate,
    _editor: Editor,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> ChecklistTemplate | JSONResponse:
    """Add a checklist template, with no tasks yet (HR and admins).

    One template at most covers each kind, department and employment type (409
    `template-exists`).
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    template = await templates.create_template(session, body)
    await idempotency.save(session, HTTPStatus.CREATED, template)
    set_etag(response, template.version)
    return template


@router.patch("/templates/{template_id}", name="update_checklist_template")
async def update_checklist_template(
    template_id: uuid.UUID,
    body: ChecklistTemplateUpdate,
    _editor: Editor,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> ChecklistTemplate:
    """Rename a template, or turn it off or on again (HR and admins); needs `If-Match`."""
    template = await templates.update_template(session, template_id, body, if_match)
    set_etag(response, template.version)
    return template


@router.post(
    "/templates/{template_id}/tasks",
    name="add_template_task",
    status_code=HTTPStatus.CREATED,
    response_model=TemplateTask,
)
async def add_template_task(
    template_id: uuid.UUID,
    body: TemplateTaskCreate,
    _editor: Editor,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> TemplateTask | JSONResponse:
    """Add a task to a template (HR and admins).

    Refused (422 `template-invalid`) for an offset outside -90 to 180 days, and for a task that
    revokes access in an onboarding template, beside another one, or not owned by `it`.
    """
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    task = await templates.add_task(session, template_id, body)
    await idempotency.save(session, HTTPStatus.CREATED, task)
    set_etag(response, task.version)
    return task


@router.patch("/template-tasks/{template_task_id}", name="update_template_task")
async def update_template_task(
    template_task_id: uuid.UUID,
    body: TemplateTaskUpdate,
    _editor: Editor,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> TemplateTask:
    """Change a template's task (HR and admins); needs `If-Match`.

    Checklists already made keep their copies of it.
    """
    task = await templates.update_task(session, template_task_id, body, if_match)
    set_etag(response, task.version)
    return task


@router.delete(
    "/template-tasks/{template_task_id}",
    name="remove_template_task",
    status_code=HTTPStatus.NO_CONTENT,
)
async def remove_template_task(
    template_task_id: uuid.UUID, _editor: Editor, session: SessionDep
) -> None:
    """Remove a task from its template (HR and admins); checklists already made keep theirs."""
    await templates.remove_task(session, template_task_id)
