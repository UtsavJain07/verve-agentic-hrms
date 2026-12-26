"""The problems of fairness audits, as problem details."""

from verve.core.errors import Conflict


class FairnessAuditInProgress(Conflict):
    """The job already has a fairness audit queued or running (409)."""

    slug = "fairness-audit-in-progress"
    title = "Fairness audit in progress"


class NotEnoughScreenings(Conflict):
    """A fairness audit needs at least three finished screenings of the job (409)."""

    slug = "not-enough-screenings"
    title = "Not enough screenings"
