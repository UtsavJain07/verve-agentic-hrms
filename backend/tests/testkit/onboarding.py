"""Onboarding for tests: hires and their checklists."""

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any, Final

import httpx

from verve.jobs import schedules
from verve.jobs.deps import JobDeps
from verve.modules.identity.schemas import Persona

V1: Final = "/api/v1"


async def hire(
    api: httpx.AsyncClient,
    hr: dict[str, str],
    application_id: str,
    *,
    idempotency_key: str | None = None,
) -> httpx.Response:
    """Hire the candidate of an application's accepted offer as HR would: read, preview, hire.

    The application's `ETag` goes in `If-Match`, and the preview's proposed work email is taken.

    Args:
        api: A client of the app.
        hr: The headers of an HR user.
        application_id: The application.
        idempotency_key: The request's key; a new one when not given.

    Returns:
        The hire's response.
    """
    application = f"{V1}/recruiting/applications/{application_id}"
    current = await api.get(application, headers=hr)
    assert current.status_code == 200, current.text
    preview = await api.get(f"{application}/hire-preview", headers=hr)
    assert preview.status_code == 200, preview.text
    return await api.post(
        f"{application}/hire",
        headers=hr
        | {
            "If-Match": current.headers["etag"],
            "Idempotency-Key": idempotency_key or str(uuid.uuid4()),
        },
        json={"work_email": preview.json()["work_email"]},
    )


async def every_onboarding_event(
    api: httpx.AsyncClient,
    sign_in: Callable[[Persona], dict[str, str]],
    deps: JobDeps,
    application_id: str,
    when: datetime,
) -> dict[str, Any]:
    """Make one event of each onboarding topic, as people and the daily job would.

    Meera hires the candidate of the application's accepted offer (`application.hired`, and
    `checklist.created` for the owners of the new checklist's tasks); the daily reminder at `when`
    reminds the owners of overdue tasks (`checklist.task_overdue`), which the seeded company has.

    Args:
        api: A client of the app.
        sign_in: Headers that sign in as a persona.
        deps: The worker's job dependencies.
        application_id: An application whose offer was accepted, such as the one
            `every_recruiting_event` leaves.
        when: The reminder's scheduled time.

    Returns:
        The hire's answer.
    """
    hired = await hire(api, sign_in(Persona.MEERA), application_id)
    assert hired.status_code == 201, hired.text
    await schedules.remind_onboarding(deps, when)
    result: dict[str, Any] = hired.json()
    return result
