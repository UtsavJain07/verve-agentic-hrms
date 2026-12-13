"""The problems recruiting answers with, as problem details.

A move the pipeline refuses is core's `ApplicationStageConflict` (409 `application-stage`):
the database's stage guard refuses the same moves, and core maps its error to that problem.
"""

from verve.core.errors import Conflict, Forbidden, ValidationFailed


class HiringManagerInvalid(ValidationFailed):
    """The hiring manager must be an active employee whose user is a manager, HR or admin (422)."""

    slug = "hiring-manager-invalid"
    title = "Hiring manager invalid"


class GradeBandInvalid(ValidationFailed):
    """The grade band is upside down, or the grade is outside it (422)."""

    slug = "grade-band-invalid"
    title = "Grade band invalid"


class ReasonRequired(ValidationFailed):
    """Closing an application needs a reason of its own kind, and `other` a note (422)."""

    slug = "reason-required"
    title = "Reason required"


class InterviewSlot(ValidationFailed):
    """An interview starts in the future and lasts at most four hours (422)."""

    slug = "interview-slot"
    title = "Interview slot"


class PanelInvalid(ValidationFailed):
    """A panel has one to five distinct people who are active or on notice (422)."""

    slug = "panel-invalid"
    title = "Panel invalid"


class OfferTemplateInvalid(ValidationFailed):
    """The offer template uses a placeholder the letter cannot fill (422)."""

    slug = "offer-template-invalid"
    title = "Offer template invalid"


class NotOnPanel(Forbidden):
    """Only a panelist with an open seat submits a scorecard (403)."""

    slug = "not-on-panel"
    title = "Not on the panel"


class RequisitionState(Conflict):
    """The requisition is not in a state that allows this action (409)."""

    slug = "requisition-state"
    title = "Requisition state"


class OpenApplications(Conflict):
    """The requisition still has open applications to close first (409)."""

    slug = "open-applications"
    title = "Open applications"


class RequisitionFilled(Conflict):
    """Every opening of the requisition is filled (409)."""

    slug = "requisition-filled"
    title = "Requisition filled"


class OfferLive(Conflict):
    """The application has a live offer, which must be withdrawn first (409)."""

    slug = "offer-live"
    title = "Live offer"


class AlreadyApplied(Conflict):
    """The candidate already applied for this requisition (409)."""

    slug = "already-applied"
    title = "Already applied"


class AlreadyHired(Conflict):
    """The application's candidate was already hired (409)."""

    slug = "already-hired"
    title = "Already hired"


class InterviewState(Conflict):
    """The interview, or its application, is not in a state that allows this action (409)."""

    slug = "interview-state"
    title = "Interview state"


class ScorecardExists(Conflict):
    """The panelist already submitted a scorecard for this interview (409)."""

    slug = "scorecard-exists"
    title = "Scorecard exists"


class OfferState(Conflict):
    """The offer is not in a state that allows this action (409)."""

    slug = "offer-state"
    title = "Offer state"


class OfferExists(Conflict):
    """The application already has a live offer (409)."""

    slug = "offer-exists"
    title = "Offer exists"


class OfferNotAccepted(Conflict):
    """The application has no accepted offer to hire from (409)."""

    slug = "offer-not-accepted"
    title = "Offer not accepted"
