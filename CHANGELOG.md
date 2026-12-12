# Changelog

All notable changes to Verve are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0] - 2026-12-11
Payroll, Performance and Announcements: payroll computed by a deterministic engine from cited
rules, with a four-eyes finalize and records the database refuses to change; payslips; reviews,
goals and a 9-box; and announcements for the whole company or part of it.

### Added
- Payroll rules as data: one YAML file per financial year (FY 2026-27 ships) with the provident
  fund ceilings by date, state insurance, professional tax for Karnataka, Maharashtra and
  Haryana, the new-regime income-tax slabs, rebate with marginal relief, surcharge and cess, a
  rounding rule for each component and the anomaly thresholds, each with its official source.
  The API and the worker refuse to start with an invalid file, `verve payroll check-rules` runs
  the same check, `GET /payroll/rules/{fy}` shows a file with its sources, and every run and
  payslip records the version of the rules it used.
- A pure payroll engine in decimal arithmetic: CTC split by salary structure for each pay
  revision in force during the month, loss of pay and proration by working days, provident fund
  (September 2026's change of ceiling split by days), state insurance with its contribution-period
  cover, professional tax by state, and the month's income tax from a projection of the year.
  Thirteen golden payslips worked out by hand match it to the paisa, line by line, and property
  tests check it on 1,000 random cases each.
- Salary structures (basic as a share of CTC, HRA as a share of basic, the employer's provident
  fund inside CTC, the special allowance as the balance), and pay revisions that HR creates with
  a structure.
- Payroll runs from draft to paid, where every step outside the transition table is refused.
  Computing is a background job with live progress over the event stream; a newer compute always
  wins over an older one, recomputing gives the same results, and a thousand people take under
  five seconds.
- Eight anomaly checks with severities, which HR accepts with a note. An open high anomaly blocks
  review, and a recompute keeps the acceptances whose numbers did not change.
- A four-eyes finalize through the approvals inbox: the finalizer is an HR user who neither asked
  for the latest compute nor submitted the run, which the API and a database CHECK both hold.
  Admins take no part in payroll.
- Final runs that never change: triggers refuse every insert, update and delete of a final run's
  payslips, lines, totals and anomalies, whoever sends it (`409 record-final`).
- Payslips with earnings, deductions, employer contributions, the year's tax projection and a
  snapshot of the person. People see their own once a run is final, HR sees all, and admins see
  one only through an audited break-glass read.
- Bank-account changes that HR approves in the inbox; only the masked number is stored.
- Performance: a grade ladder; half-year review cycles that create every review when they start;
  self and then manager reviews with ratings from 1 to 5; goals with key results whose progress
  is worked out when read; and a 9-box that managers fill for their reporting line and HR for
  everyone, audited, where nobody sees their own placement.
- Announcements: Markdown posts for everyone, departments or offices; drafts, scheduled posts
  that a job publishes every five minutes, one pinned post, notifications for important posts,
  and reactions shown as counts.
- Notifications and emails when a run is computed, waits for review or is decided, payslips are
  released, a bank-account change is asked for or decided, a review is submitted or completed,
  and an important post is published.
- Pages:
  - Payroll: runs with a state stepper, and a run's page with live progress, a sankey of where
    the money goes, department bars, an anomalies panel with bulk accept, the payslip table and a
    finalize dialog that explains the four-eyes rule.
  - Payslips: a donut of where the pay goes, the tax projection and a print view, with a
    break-glass prompt for admins.
  - Approval cards for payroll runs (finalized from the inbox) and bank-account changes, and a
    bank-account drawer on your own profile.
  - Performance: goals with key-result bars and check-ins, review forms, HR's cycle admin, and a
    9-box board where people are dragged, or moved with the keyboard.
  - Announcements: a pinned hero post, reactions and a Markdown composer with drafts and
    scheduling.
  - The Command Center's latest announcements, and grade fields that pick from the ladder.
- Decision record 012 (deterministic engines compute; a language model only explains).

### Changed
- The seeded company gains the default salary structure, a finalized payroll run for each month
  of the financial year before the anchor's, a pending bank-account change, the grade ladder, two
  review cycles with reviews, goals and 9-box placements, and announcements with reactions;
  `verve seed --if-empty` adds them to a company seeded by an earlier version.
- The approvals engine also decides payroll runs and bank-account changes. Their cards carry no
  money, because admins can list approvals.
- A job change between two ranked grades is recorded as a promotion or a demotion, and while the
  ladder has grades, people can only be given one of them.
- `.env.example` documents `PAYROLL_RULES_DIR`, an optional folder of rules files.
- The `e2e` workflow runs two more journeys: a month's payroll (Meera computes and submits it,
  Rohan finalizes it from the inbox, Priya reads the payslip) and the talent pages (a goal
  check-in, a reaction, a 9-box move with the keyboard, a draft post).
- The `e2e` workflow prints the Docker, Compose and Buildx versions before it starts the stack,
  so a failed run's log shows what ran.
- Navigation: Payslips and Payroll (for HR), Performance and Announcements leave "Arriving
  next", which keeps Recruiting and Vera.
- The landing page lights the Payroll, Performance and Announcements tiles. Recruiting, the MCP
  server, VerveBench and Vera stay outlined, as still being built.
- Unit tests wait up to five seconds for what a page shows after a request, so a busy machine no
  longer fails them.
- Every page loads about 3 KB less JavaScript: the error and not-found pages, which every page
  loads, use plain links instead of carrying their own copy of the router's link code.
- The logo inside the app no longer prefetches the public home page on every page load.
- Tests that time the code share one rule: a plain run must meet the budget, and a run under
  coverage or a debugger gets three times as long, so CI's coverage run can't fail on a slow
  runner.

### Fixed
- `make up` works on Docker Compose 2.x, because the worker has a real health check (its
  heartbeat) instead of a disabled one.
- The audit log's filters offered only the actions and kinds of record from 0.2.0. They now
  offer all 77 actions, grouped by topic, and all 23 kinds, and a test fails when the API records
  an action the filter does not offer. A person's timeline names every event it can show, such
  as a pay revision, a bank-account change or an HR leave adjustment.
- The performance pages tripped the content security policy: the first time Zod parsed an
  object, it checked whether it may use `eval`, which the policy forbids. Zod now runs
  without that check (`src/lib/zod.ts`), and lint keeps every import going through it.
- The goals and 9-box pages skipped a heading level. Their goals, people and cells are now
  headed at level 2, under the page's title.
- Opened directly while the server was busy, the 9-box could stay on its loading outline until
  someone clicked in it. Its board sat inside a section that waits for the session cookie, and
  React can leave a section that arrives late without running its code. Pages whose working
  part runs in the browser (approvals, payroll and a run, the audit log, users and roles, the
  9-box) now put that part straight into the page, and it checks the viewer's role itself.
- A killed integration test run left its PostgreSQL and Redis containers running. The
  testcontainers reaper now mounts the Docker socket as the daemon sees it, and the test kit
  waits for the reaper to acknowledge the session before it starts a container (on Docker
  Desktop the first connection to the reaper could be lost), so it removes them within seconds,
  on Docker Desktop too.
- The hash an `Idempotency-Key` stores of its request was a plain SHA-256 of the body, so for a
  bank-account change, whose reason and last four digits are stored anyway, anyone with a copy
  of the database could find the full number by trying every middle digit. It is now an HMAC
  keyed with a secret derived from the app's JWT secret.
- HR and admins could read their own 9-box placement in the audit log. A restrictive policy now
  hides the 9-box events about the reader, and the chain check runs as the system so it still
  sees every event.

## [0.3.0] - 2026-12-10
Time, Leave and Approvals: attendance, leave balances kept in a ledger the database guards, one
approval engine with impact briefs, background jobs and realtime notifications.

### Added
- `verve worker`, a background worker in the compose stack: a PostgreSQL job queue
  (procrastinate) runs event consumers and periodic jobs, with retries, a sweep that requeues
  jobs whose worker stopped, and an admin view of failed jobs with an audited retry.
- A transactional outbox: services record events in the same transaction as their change, and a
  relay (woken by `NOTIFY`, with a 5-second sweep) hands them to idempotent consumers, so each
  notification and email is created once, even after a crash.
- In-app notifications with an unread count, read marks and per-kind email preferences; a
  server-sent event stream, `/api/v1/stream`, that pushes new notifications to every open tab
  through Redis pub/sub or PostgreSQL `LISTEN`/`NOTIFY`; and a mock email outbox that admins can
  read (nothing is sent).
- Attendance: clock in and out from the office or home, half days under four hours, a month view
  and a team board, corrections that go through an approval, and a nightly job that closes
  forgotten punches. Holidays per office for 2026 and 2027.
- Leave: leave types managed by HR; balances computed from an insert-only ledger (monthly or
  upfront accrual, prorated for joiners, a year-end expiry above the carry-forward cap, HR
  adjustments); requests by the half day with a live preview of the working days, the balance
  and who else is out; cancelling, and withdrawing the rest of leave that has started; an
  exclusion constraint that refuses overlapping leave even for requests sent at the same moment;
  and a public "who is out" view that never shows the leave type, reason or balance.
- Approvals: one engine for leave and attendance corrections that picks the manager, the
  manager's manager or HR (never the person who asked), decisions with `If-Match`, bulk
  decisions, a 48-hour due date with daily reminders, and an impact brief for each leave request.
- `/health/ready` reports the worker as `jobs`: a heartbeat within the last minute, else
  `degraded`, never down.
- Pages: Attendance (a clock card with a ring of today's worked time, a month heatmap you can
  move through with the keyboard, corrections in a drawer) and a team board; Leave (balance
  rings, an apply drawer whose range picker greys weekends and holidays, half days and a live
  preview, and your requests with cancel or withdraw) and a team calendar that shows only who is
  out; an Approvals inbox (a card stack with the impact brief, a stamp on each decision, notes,
  bulk approval, the A, R, J and K keys and a history tab); a notification bell and drawer; admin
  pages for the email outbox and failed jobs. The Command Center shows who is out today, your
  approvals and your balances, and HR and admins can choose any team on the board and calendar.
- Live updates in the browser: the web server's `/api/stream` relays the API's stream with the
  session's token, so tokens still never reach page scripts, and a small client reconnects with
  backoff and a heartbeat watchdog. A new notification refreshes the inbox, balances and who is
  out on any open page. The status page shows the background worker.
- The `e2e` workflow runs a third journey: a leave request approved in a second browser and seen
  by the person who asked without a reload.
- Property tests (1,000 random ledger histories, working days) and concurrency tests (20
  overlapping requests at once, two approvers at once, cancelling while the manager approves).
- Decision records 011 (job queue and transactional outbox) and 014 (server-sent events).

### Changed
- The seeded company gains leave types, holidays, balances, attendance and leave in every state;
  `verve seed --if-empty` adds them to a company seeded by an earlier version.
- `make dev` also runs the worker. `.env.example` documents `WORKER_CONCURRENCY` and
  `RUN_WORKER_IN_PROCESS`, and `DATABASE_URL_DIRECT` now also gives the API and the worker their
  direct connection.
- Navigation: "Time and leave" and "Approvals" leave "Arriving next". On phones the bottom bar
  holds Home, People, Attendance and Leave, and everything else is in the account menu.

### Fixed
- CLI tests compare plain text, so they no longer fail when CI forces coloured output.

## [0.2.0] - 2026-12-10
Identity and Org: sign-in, roles, row-level security, the organisation and a tamper-evident audit
log, explored through a seeded company of 150 fictional people.

### Added
- Sign-in with email and password (Argon2id, 15 to 128 characters) and, in the `dev`, `test` and
  `demo` profiles, a role picker with five demo people. Access tokens last 15 minutes; refresh
  tokens rotate on every use, and reuse after a 30-second grace period ends the session.
- Sign-in limits: 5 attempts a minute per client IP and an account lockout after 10 failures in
  an hour, with Redis counters that fall back to memory. The web server signs the client IP it
  forwards to the API.
- Four roles with a permission matrix, and PostgreSQL row-level security on every table, driven
  by a per-transaction context. The API refuses to start as a role that could bypass it.
- People, departments, offices, private records, pay history and job history; hiring, transfers
  and exits with effective dates; directory search (trigram and full text) with cursor
  pagination; an org tree kept in a closure table; `Idempotency-Key` on creates and `If-Match`
  on updates.
- A SHA-256 hash-chained audit log written in the same transaction as each change, with
  `/audit/verify`, an audit viewer and per-person timelines. Admins read pay only through a
  break-glass request that states a reason and is audited.
- User administration: roles, deactivation and ending sessions, with the last active admin
  protected.
- `verve seed`, a deterministic demo company (the same seed and anchor date give identical rows),
  run by the stack on an empty database; `make seed` rebuilds it and
  `make set-password EMAIL=...` sets a password from the command line.
- Web app: sign-in page, the Command Center, the people directory and mosaic, profiles, add and
  edit forms, the org chart, departments, the audit log viewer, users and roles, and a ⌘K
  command palette. Session tokens live in an encrypted httpOnly cookie, and writes need a CSRF
  header and a same-origin `Origin`.
- An `e2e` workflow that runs the browser journeys (sign-in, adding an employee) with
  accessibility checks against the full stack.
- Decision records 003 (row-level security), 008 (BFF session cookies) and 015 (one company per
  deployment).

### Changed
- `make up` and `make migrate` add any secret a newer version needs to an existing `.env`
  (`JWT_SECRET`, `BFF_SHARED_SECRET`, `SESSION_SECRET`) without changing existing values.
- `make dev` passes the web server its session settings.

## [0.1.0] - 2026-12-10
Foundations: the platform skeleton that every later release builds on.

### Added
- uv workspace for the API (`verve`) and the evaluation suite (`verve-eval`), on Python 3.13,
  with ruff, strict mypy and pre-commit hooks that include secret scanning.
- FastAPI app factory with settings profiles (`dev`, `test`, `demo`, `prod`), JSON logging with
  request ids and redaction, RFC 9457 problem responses and security headers.
- `/health/live`, `/health/ready` (database, migrations and Redis, each with its latency) and
  `/api/v1/meta`.
- PostgreSQL 18 with pgvector: least-privilege roles created by `verve db bootstrap`, a
  `verve db preflight` check for new servers, async SQLAlchemy and Alembic migrations, and a base
  model with UUIDv7 keys, timestamps and optimistic locking.
- A frozen clock and seeded UUIDv7 ids for reproducible tests, anchored to the date in
  `evals/anchor.yaml`.
- Optional Redis with in-memory fallbacks.
- Next.js 16 web app with the Verve design system (dark "mosaic" and light "porcelain" themes),
  an animated landing page, the app shell, and a live system status page served through a
  backend-for-frontend proxy with a typed API client.
- Docker images for the API and the web app, a Docker Compose stack and a Makefile.
- GitHub Actions CI: backend and frontend checks, an API-client drift check, and image builds
  published to GitHub Container Registry from `main`.
- README, architecture overview, decision records 001, 002, 010 and 013, and a security policy.

[0.4.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/UtsavJain07/verve-agentic-hrms/releases/tag/v0.1.0
