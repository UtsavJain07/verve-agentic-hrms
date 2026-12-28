"""Structured logging: one JSON object per line on stdout, with secrets and personal data redacted.

structlog renders every record, including those from the standard library, Alembic and uvicorn,
so the log collector sees a single format. People get a readable console format only in the
`dev` profile when stdout is a terminal.

Redaction runs on every record, after tracebacks are formatted, and covers values stored under
sensitive keys (`password`, `token`, `authorization`, ...) as well as URL passwords, bearer tokens,
JWTs, `vrv_pat_` personal access tokens and email addresses found inside any text. The tracing
package's processor (`verve.ai.tracing.redact.redact_log_event`) then masks what a span's text
would have masked, right before the line is rendered.
"""

import logging
import re
import sys
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any, Final, TextIO

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

from verve.ai.tracing.redact import redact_log_event
from verve.core.config import AppProfile
from verve.core.jsontext import compact, plain

REDACTED: Final = "[redacted]"
_HANDLER_NAME: Final = "verve"
# Libraries whose INFO lines repeat what Verve logs itself; only their warnings are kept.
QUIET_LOGGERS: Final = ("httpx", "httpcore")

_SENSITIVE_KEY: Final = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|secret|token|authorization|cookies?|credentials?"
    r"|api_?key|private_?key|access_?key)(?:_|$)"
)
_SENSITIVE_TEXT: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # The password of a URL such as postgresql://user:password@host/db.
    (re.compile(r"(?P<head>\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)\S+(?=@)", re.IGNORECASE), "\\g<head>"),
    (re.compile(r"\bbearer\s+[\w.~+/=-]+", re.IGNORECASE), "Bearer "),
    (re.compile(r"\beyJ[\w-]*\.[\w-]+\.[\w-]*"), ""),
    (re.compile(r"\bvrv_pat_[\w-]+"), ""),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), ""),
)
# Values of these types cannot carry text, so they are logged as they are.
_SAFE_TYPES: Final = (bool, int, float, date, uuid.UUID)


def redact_text(text: str) -> str:
    """Replace URL passwords, bearer tokens, JWTs, personal access tokens and emails in `text`."""
    for pattern, prefix in _SENSITIVE_TEXT:
        text = pattern.sub(prefix + REDACTED, text)
    return text


def redact_value(key: str, value: Any) -> Any:
    """Return `value` with sensitive content redacted; `key` is the name it is logged under."""
    if _SENSITIVE_KEY.search(key.lower().replace("-", "_")):
        return REDACTED
    if value is None or isinstance(value, _SAFE_TYPES):
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {str(k): redact_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [redact_value(key, item) for item in value]
    return redact_text(str(value))


def redact_event(_logger: WrappedLogger, _method: str, event_dict: EventDict) -> EventDict:
    """Processor for structlog that applies `redact_value` to every field of an event."""
    return {key: redact_value(key, value) for key, value in event_dict.items()}


def _render_json(event_dict: EventDict, **_: Any) -> str:
    # The fallback keeps a stray object from crashing the logger; redaction already ran.
    return compact(event_dict, default=_text)


def _text(value: object) -> str:
    """Write an id, date or time as `compact` does, and anything else as its `str`."""
    try:
        return plain(value)
    except TypeError:
        return str(value)


_SHARED_PROCESSORS: Final[tuple[Processor, ...]] = (
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_log_level,
    structlog.stdlib.add_logger_name,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
)


def configure_logging(profile: AppProfile, *, stream: TextIO | None = None) -> None:
    """Route structlog and standard-library logging to `stream` through one formatter.

    Calling it again replaces the previous configuration, so app factories and tests can call it
    freely.

    Args:
        profile: The settings profile; `dev` on a terminal gets the console format.
        stream: Where to write log lines; defaults to stdout.
    """
    output = stream if stream is not None else sys.stdout
    renderer: Processor = (
        structlog.dev.ConsoleRenderer(exception_formatter=structlog.dev.plain_traceback)
        if profile is AppProfile.DEV and output.isatty()
        else structlog.processors.JSONRenderer(serializer=_render_json)
    )
    structlog.configure(
        processors=[
            *_SHARED_PROCESSORS,
            structlog.processors.StackInfoRenderer(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            # Tracebacks become text before redaction, so secrets inside them are caught too.
            structlog.processors.format_exc_info,
            redact_event,
            # The same masking as spans get, last before the line is written.
            redact_log_event,
            renderer,
        ],
    )
    handler = logging.StreamHandler(output)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    # Replace only our own handler: test runners attach handlers of their own to the root.
    for existing in [h for h in root.handlers if h.get_name() == _HANDLER_NAME]:
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
    # The request middleware writes one access line per request, with its request id, and
    # keeps healthy probes at DEBUG; uvicorn's own access log would repeat every request.
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
    # The HTTP client writes one INFO line per request with its URL, which can carry an account
    # id; the gateway's own `llm_call` line already records every model call.
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
