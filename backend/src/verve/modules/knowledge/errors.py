"""The problems the knowledge library answers with, as problem details."""

from verve.core.errors import Conflict, ValidationFailed


class DocumentExists(Conflict):
    """Another document already has this key (409)."""

    slug = "document-exists"
    title = "Document exists"


class DraftExists(Conflict):
    """The document already has a draft version; publish or discard it first (409)."""

    slug = "draft-exists"
    title = "Draft exists"


class VersionUnchanged(Conflict):
    """The file is the same as the document's latest version (409)."""

    slug = "version-unchanged"
    title = "Version unchanged"


class VersionState(Conflict):
    """The version is not in a state that allows this, such as publishing a published one (409)."""

    slug = "version-state"
    title = "Version state"


class NotIndexed(Conflict):
    """Only a version whose passages are indexed can be published (409)."""

    slug = "not-indexed"
    title = "Not indexed"


class AudienceInvalid(ValidationFailed):
    """A department or office of the audience does not exist (422)."""

    slug = "audience-invalid"
    title = "Audience invalid"


class EffectiveDateInvalid(ValidationFailed):
    """A new version takes effect today at the earliest, after the current one (422)."""

    slug = "effective-date-invalid"
    title = "Effective date invalid"
