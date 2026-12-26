"""The problems of rubrics and AI screening, as problem details."""

from verve.core.errors import Conflict, ValidationFailed


class RubricInvalid(ValidationFailed):
    """The rubric breaks a rule, or the job has no description to draft one from (422)."""

    slug = "rubric-invalid"
    title = "Rubric invalid"


class RubricNotEditable(Conflict):
    """Only a draft rubric can be changed or submitted (409)."""

    slug = "rubric-not-editable"
    title = "Rubric not editable"


class RubricDraftExists(Conflict):
    """The job already has a draft or pending rubric: edit it instead (409)."""

    slug = "rubric-draft-exists"
    title = "Rubric draft exists"


class RubricNotApproved(Conflict):
    """Screening needs the job's rubric to be approved first (409)."""

    slug = "rubric-not-approved"
    title = "Rubric not approved"


class ScreeningInProgress(Conflict):
    """The job already has a screening batch queued or running (409)."""

    slug = "screening-in-progress"
    title = "Screening in progress"


class NothingToScreen(Conflict):
    """No application of the job can be screened: none is open with an extracted resume (409)."""

    slug = "nothing-to-screen"
    title = "Nothing to screen"
