"""The problems of Ask your data, as problem details."""

from verve.core.errors import Conflict, ValidationFailed


class SqlRejected(ValidationFailed):
    """The SQL drafted for the question broke a rule of the validator, twice (422)."""

    slug = "sql-rejected"
    title = "SQL rejected"


class SqlFailed(ValidationFailed):
    """The SQL drafted for the question failed when it ran, twice (422)."""

    slug = "sql-failed"
    title = "SQL failed"


class SqlTimeout(ValidationFailed):
    """The SQL drafted for the question ran longer than the time limit (422)."""

    slug = "sql-timeout"
    title = "SQL timed out"


class QuestionRefused(ValidationFailed):
    """The question was refused before any SQL was drafted (422)."""

    slug = "question-refused"
    title = "Question refused"


class PinLimit(Conflict):
    """A person pins at most eight answers: unpin one first (409)."""

    slug = "pin-limit"
    title = "Pin limit"
