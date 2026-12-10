# ADR 003: Row-level security as defence in depth

- Status: accepted
- Date: 2026-12-10

## Context
An HR system holds data that most people may not see: home addresses, bank details, salaries.
Verve will reach the same tables through several surfaces: pages, the copilot's tools, retrieval,
text-to-SQL and an MCP server. Permission checks in application code are necessary, but a single
missed check, or a query an AI component builds, would expose rows. The database should refuse
those rows on its own.

## Decision
- PostgreSQL row-level security (RLS) is enabled on every table that holds personal or sensitive
  data. Policies read the caller from transaction-local settings (`app.user_id`,
  `app.employee_id`, `app.role`), which the API sets with `set_config(…, true)` at the start of
  every transaction. Session-level `SET` is never used, so nothing leaks between requests that
  share a pooled connection.
- A missing or empty setting means "nobody": helpers return `NULL` and every policy denies,
  without raising an error.
- The API connects as `verve_app`: not a superuser, no `BYPASSRLS`, owning no table. It refuses to
  start, and reports itself not ready, if any of that stops being true. The table owner,
  `verve_owner`, runs only migrations, the seed and restores, so `FORCE ROW LEVEL SECURITY` is not
  needed, and it would block `COPY` restores.
- Policy helpers are `SECURITY INVOKER` and `STABLE`, with a fixed `search_path`, and policies call
  them as `(SELECT …)` so each runs once per query. Reporting lines are checked with `EXISTS`
  against `app.reporting_closure`, a closure table that a trigger keeps in step with each
  employee's manager.
- Public, private and pay data live in separate tables (`employees`, `employee_private`,
  `compensations`), so each policy stays simple: everyone sees the directory; private records go
  to the person, their reporting line and HR; pay goes to the person and HR only.
- An admin can read someone's pay only through an explicit break-glass request with a reason. It
  turns on `app.break_glass` for that one transaction and writes an audit record.

## Consequences
- A bug in a service, an injected query or a generated SQL statement still can't widen access.
- Every protected table needs a policy and a test. A matrix test runs raw SQL as `verve_app` for
  each role, table and operation, including a reused connection with no context.
- Jobs and the seed must set an explicit `system` context, which makes their access visible.

## Alternatives considered
- **Application checks only**: simpler, but one missed check is a leak.
- **A separate database per role**: impractical, and still no row-level granularity.
- **Views per role**: duplicate logic and need every query to pick the right view.
