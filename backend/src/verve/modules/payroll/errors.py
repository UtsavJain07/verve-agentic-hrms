"""The problems payroll answers with, as problem details."""

from verve.core.errors import Conflict, Forbidden, ValidationFailed


class PayrollRunExists(Conflict):
    """The month already has a payroll run (409)."""

    slug = "payroll-run-exists"
    title = "Payroll run exists"


class PeriodNotOpen(ValidationFailed):
    """A run may only be created for the current or the previous month (422)."""

    slug = "period-not-open"
    title = "Period not open"


class NoRulesForPeriod(ValidationFailed):
    """No payroll rules file covers the month's financial year (422)."""

    slug = "no-rules-for-period"
    title = "No rules for period"


class PayrollRunState(Conflict):
    """The run is not in a state that allows this action (409)."""

    slug = "payroll-run-state"
    title = "Payroll run state"


class OpenAnomalies(Conflict):
    """A high-severity anomaly is still open, so the run cannot go to review (409)."""

    slug = "open-anomalies"
    title = "Open anomalies"


class RulesChanged(Conflict):
    """The payroll rules changed since the run was computed; compute it again (409)."""

    slug = "rules-changed"
    title = "Rules changed"


class FourEyes(Forbidden):
    """The caller computed or submitted the run, so someone else must finalize it (403)."""

    slug = "four-eyes"
    title = "Four eyes"


class AnomalyNotOpen(Conflict):
    """The anomaly is no longer open, or its run is not waiting for review (409)."""

    slug = "anomaly-not-open"
    title = "Anomaly not open"


class StructureInvalid(ValidationFailed):
    """The salary structure leaves no room for the special allowance, or breaks a rule (422)."""

    slug = "structure-invalid"
    title = "Structure invalid"


class BankChangePending(Conflict):
    """The person already has a bank-account change waiting for HR (409)."""

    slug = "bank-change-pending"
    title = "Bank change pending"
