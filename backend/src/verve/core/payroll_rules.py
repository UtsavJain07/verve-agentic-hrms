"""The payroll rules a process loads when it starts, and the dependency that hands them to routes.

The API and the worker load every rules file once, at startup, and refuse to start if one is
invalid: pay must never be computed with rules nobody checked, and a bad file should stop a
deploy, not the first payroll run. Routes read the loaded book through `payroll_rules`; jobs
find it in their dependencies.
"""

from pathlib import Path
from typing import Annotated, cast

import structlog
from fastapi import Depends, Request

from verve.modules.payroll.rules import RulesBook, RulesError, default_rules_dir, load_rules_dir

log = structlog.get_logger(__name__)


def rules_dir(configured: Path | None) -> Path:
    """Return the configured rules folder (`PAYROLL_RULES_DIR`), or the package's own."""
    return configured if configured is not None else default_rules_dir()


def load_payroll_rules(configured: Path | None) -> RulesBook:
    """Load every rules file of the configured folder, or of the package's own.

    Args:
        configured: `PAYROLL_RULES_DIR`, if set.

    Returns:
        The rules, by financial year.

    Raises:
        RulesError: If a rules file is invalid; the caller must not start.
    """
    folder = rules_dir(configured)
    try:
        return load_rules_dir(folder)
    except RulesError as exc:
        log.critical("payroll_rules_invalid", folder=str(folder), detail=str(exc))
        raise


def payroll_rules(request: Request) -> RulesBook:
    """FastAPI dependency returning the rules the API loaded at startup."""
    return cast("RulesBook", request.app.state.payroll_rules)


PayrollRulesDep = Annotated[RulesBook, Depends(payroll_rules)]
