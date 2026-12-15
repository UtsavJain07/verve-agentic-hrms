"""The problems a decision in the approvals inbox answers with."""

from verve.core.errors import Conflict, Forbidden


class ApprovalNotYours(Forbidden):
    """The caller may not decide this approval (403)."""

    slug = "approval-not-yours"
    title = "Not your approval"


class ApprovalDecided(Conflict):
    """The approval was already decided, cancelled or expired (409)."""

    slug = "approval-decided"
    title = "Approval already decided"
