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


class PreviewChanged(Conflict):
    """A proposed change's preview changed since its person saw it; the new one is shown (409).

    Raised for the assistant's proposals and for the changes an MCP client asks for.
    """

    slug = "preview-changed"
    title = "The preview changed"
