# Changelog

All notable changes to Verve are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[0.3.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/UtsavJain07/verve-agentic-hrms/releases/tag/v0.1.0
