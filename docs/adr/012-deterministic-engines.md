# ADR 012: Deterministic engines compute; the language model only explains

- Status: accepted
- Date: 2026-12-10

## Context
From v0.4 Verve computes pay: earnings from a salary structure and the days worked, provident
fund, state insurance, professional tax and income tax deducted at source, every month, for
everyone. A wrong rupee here is a real harm, and a payslip is a document of its month: an auditor
must be able to ask, years later, exactly why it shows what it shows, and get the same answer.

The statutory numbers change. The provident-fund wage ceiling rose in the middle of the 2026-27
financial year, the Income-tax Act, 2025 renumbered every provision, and the Labour Codes changed
what counts as wages. A rule that is hard to find in the code, or written down without its
source, is a rule nobody can check.

From v0.7 an assistant built on a language model answers questions about pay. Models are good at
explaining and bad at arithmetic, and they never give the same answer twice by design.

## Decision
- **Money is computed by a pure engine** (`modules/payroll/engine`): no I/O, no clock, no logging,
  no randomness. The same inputs always give the same payslip. All amounts are `Decimal`, under a
  context that traps any mix with floats. Each amount is rounded once, by a stated rule.
- **The rules are data with sources, one file per financial year**
  (`modules/payroll/rules/FY2026-27.yaml`).
  - Every rate, ceiling, slab and rounding mode names the official source it comes from (Gazette
    notifications, the Acts, EPFO, ESIC and state departments), with the date it was checked.
  - The file is validated strictly at startup and by `verve payroll check-rules`. It rejects
    unknown keys, floats, rates outside [0, 1], unsorted or gapped slabs, unknown sources and dates
    outside the year. An invalid file stops the API and the worker instead of paying people wrongly.
  - Each run records the file's version (`FY2026-27+` and a hash of its bytes). Finalizing a run
    computed under another version is refused until it is recomputed.
- **Every line explains itself.** A payslip line carries its basis: rate, base, cap, rounding and
  source. The income-tax line carries the full annual projection (income, standard deduction,
  slabs, rebate, marginal relief, surcharge, cess, tax already deducted, months left).
- **Checks are rules too.** Anomalies (a large change in net pay, a jump in tax, a missing bank
  account, more than five days of loss of pay) come from thresholds in the rules file, and each
  records the numbers behind it.
- **People decide; the database holds them to it.**
  - One HR user computes and submits a run; a different one finalizes it. A `CHECK` constraint
    enforces this four-eyes rule as well as the API.
  - Once a run is final, triggers refuse any change to it or its payslips, even from the table owner.
- **The language model only explains.** The assistant (v0.7) reads payslip lines, their bases, the
  tax projection and anomaly details through read-only tools, and says what they mean. It never
  computes an amount, never changes a run and never finalizes one.

## Consequences
- **Reproducible pay.** Recomputing a run gives identical rows apart from ids and timestamps, and
  a payslip can be re-derived from its inputs and its rules version.
- **Tests at three levels:**
  - golden payslips, each with its arithmetic written out step by step for a person to check;
  - property tests: tax never falls as income rises; marginal relief never charges more than
    the income above a threshold; contributions never exceed their ceiling; net = gross − deductions;
  - a 1,000-payslip benchmark.
- **A new financial year needs a new, verified rules file** before its first run. Without one,
  creating a run answers 422 `no-rules-for-period`; it never falls back to last year's numbers.
- **Interpretations are explicit.** Where the law leaves a choice, the choice is made once in the
  rules file or the engine and stated in the README's payroll section. Examples: which wages count
  for provident fund, how a mid-month ceiling change is split, and how monthly tax is rounded.
- Changing a statutory value is a reviewed change to a data file, not a code change.
- The engine is simplified and illustrative, not tax advice. The README says so, and so does every
  payslip.

## Alternatives considered
- **Let the model compute pay**: non-deterministic, impossible to audit, and wrong in ways that
  look right.
- **Constants in the code**: values without sources or dates, scattered across modules, and a
  code change for every notification.
- **Rules in database tables edited in the UI**: needs an editing interface with its own
  validation, history and permissions. The file is reviewed like code and versioned by its hash.
  This may come later.
- **A payroll library**: none covers the Income-tax Act, 2025 and the Labour Codes, and pay is
  the core of the product, not a detail to outsource.
