"""Time budgets: one rule for every test that times the code.

A budget is for the code as the worker runs it, untraced; a plain `pytest` run checks it. A tracer
(coverage, as CI runs the whole suite, or a debugger) slows the Python side down, and CI's runners
are slower than a laptop, so under one the budget is `TRACED_FACTOR` times larger. That still
catches a gross regression, such as one query per person, without failing on a slow runner.
"""

import sys
from typing import Final

TRACED_FACTOR: Final = 3


def traced() -> bool:
    """Whether coverage or a debugger traces this run (by `sys.settrace` or `sys.monitoring`)."""
    monitoring = sys.monitoring
    return sys.gettrace() is not None or any(
        monitoring.get_tool(tool) is not None
        for tool in (monitoring.DEBUGGER_ID, monitoring.COVERAGE_ID)
    )


def budget(seconds: float) -> float:
    """The time a timed test allows: `seconds` untraced, `TRACED_FACTOR` times that traced."""
    return seconds * (TRACED_FACTOR if traced() else 1)
