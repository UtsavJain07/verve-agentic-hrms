"""The problems the knowledge library answers with: their statuses and slugs."""

from http import HTTPStatus

import pytest

from verve.core.errors import Conflict, DomainError, ValidationFailed
from verve.modules.knowledge.errors import (
    AudienceInvalid,
    DocumentExists,
    DraftExists,
    EffectiveDateInvalid,
    NotIndexed,
    VersionState,
    VersionUnchanged,
)


@pytest.mark.parametrize(
    ("problem", "status", "slug"),
    [
        (DocumentExists, HTTPStatus.CONFLICT, "document-exists"),
        (DraftExists, HTTPStatus.CONFLICT, "draft-exists"),
        (VersionUnchanged, HTTPStatus.CONFLICT, "version-unchanged"),
        (VersionState, HTTPStatus.CONFLICT, "version-state"),
        (NotIndexed, HTTPStatus.CONFLICT, "not-indexed"),
        (AudienceInvalid, HTTPStatus.UNPROCESSABLE_CONTENT, "audience-invalid"),
        (EffectiveDateInvalid, HTTPStatus.UNPROCESSABLE_CONTENT, "effective-date-invalid"),
    ],
)
def test_each_problem_has_its_status_and_slug(
    problem: type[DomainError], status: HTTPStatus, slug: str
) -> None:
    error = problem()

    assert (error.status, error.slug) == (status, slug)
    assert error.detail == problem.title
    assert issubclass(problem, Conflict if status is HTTPStatus.CONFLICT else ValidationFailed)
