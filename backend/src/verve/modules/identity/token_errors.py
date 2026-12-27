"""The problems a personal access token's creation can run into."""

from verve.core.errors import Conflict, ValidationFailed


class TokenLimit(Conflict):
    """The person already has as many active tokens as allowed (409)."""

    slug = "token-limit"
    title = "Too many active tokens"


class TokenNameTaken(Conflict):
    """Another of the person's tokens that is not revoked has this name (409)."""

    slug = "token-name-taken"
    title = "Token name taken"


class ScopeNotAvailable(ValidationFailed):
    """A scope the person's role cannot use: none of its tools is open to the role (422)."""

    slug = "scope-not-available"
    title = "Scope not available"
