"""The payroll engine: pure functions from pay, attendance and rules to payslips.

Nothing here reads a database, a file or the clock, and nothing logs. Every amount is an exact
`Decimal`, computed under a context that refuses floats, and every statutory number comes from a
validated rules file. Import from the submodules: `types` (inputs and outputs), `money`
(rounding), `split` (CTC into components), `attendance` (paid days and loss of pay), `statutory`
(PF, ESI, professional tax), `tax` (income tax and TDS), `payslip` (one person's month),
`anomalies` (checks on a computed month), `summary` (a run's totals) and `records` (results as
the payroll tables store them).
"""
