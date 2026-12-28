# Verve architecture

This is a living overview: each release extends it. It describes what exists in v0.8.0 and the
direction the next releases take. Key decisions are recorded as [ADRs](adr/).

## Principles
1. **Code computes, the language model explains.** Balances, payroll, eligibility and permissions
   are deterministic code. A model routes, retrieves, drafts and explains, and never decides access.
2. **AI proposes, people decide.** Every change an AI agent or an AI client wants to make becomes a
   proposed action that a person approves.
3. **Least privilege, twice.** Code checks permissions, and PostgreSQL row-level security refuses
   rows a user may not read even if that code is wrong.
4. **Measured, not claimed.** Behaviour that matters has tests or evaluations, and published
   numbers come from reports.
5. **Degrade, don't fail.** If an optional dependency is down, the core system keeps working and
   says clearly what is degraded.
6. **PostgreSQL for everything durable** (ADR 002), with Redis as an optional accelerator.
7. **$0 to run**: free tiers and freely licensed components.

## Containers
```mermaid
flowchart TB
  subgraph Browser
    UI[React 19 pages]
  end
  subgraph Web["web: Next.js 16"]
    PAGES[App Router pages]
    BFF["route handlers: /api/auth/*, /api/proxy/*, /api/stream, /api/health"]
  end
  subgraph API["api: FastAPI"]
    SYS["system module: /health/live, /health/ready, /api/v1/meta"]
    MODS["modules: identity, org, audit, dashboard, time, leave, approvals, payroll, performance, comms, files, recruiting, onboarding, knowledge, analytics, notifications, admin"]
    CORE["core: settings, logging, errors, middleware, clock, ids, db, redis, broker, security, RLS context"]
  end
  subgraph Worker["worker: verve worker"]
    RELAY[outbox relay]
    JOBS["job queue: event consumers, periodic jobs"]
  end
  PG[("PostgreSQL 18 + pgvector")]
  RD[("Redis 8, optional")]
  UI --> PAGES
  UI -->|same-origin fetch, event stream| BFF
  BFF -->|server-side HTTP| SYS
  BFF -->|server-side HTTP, bearer token| MODS
  SYS --> CORE
  MODS --> CORE
  CORE --> PG
  CORE -.-> RD
  RELAY --> PG
  JOBS --> PG
  JOBS -.->|realtime events| RD
```

| Container | Local stack (`make up`) | Notes |
|---|---|---|
| web | `web` service, Next.js standalone server, port 3000 | non-root image |
| api | `api` service, one uvicorn worker, port 8000 | non-root image, `verve` command line; Vera's runs execute here, under a supervisor (see [Copilot](#copilot-adr-004-adr-005)) |
| worker | `worker` service, `verve worker` from the API image | the job queue and the outbox relay; no port; healthy while its heartbeat is under a minute old, which the API's readiness also reports |
| migrate | one-shot `verve db bootstrap && verve migrate && verve seed --if-empty && verve evals load /app/evals/reports --if-changed` | the only step that holds database admin credentials; seeds the demo company into an empty database and loads the evaluation reports the image carries into the Quality pages, skipping any already loaded |
| db | `pgvector/pgvector:0.8.7-pg18` | data in a named volume; pgvector pinned so the laptop, CI and Neon run one version |
| redis | `redis:8-alpine` | no persistence; optional for the API |
| AI providers | outside the stack: Groq (chat) and Cloudflare Workers AI (embeddings, rerank) | reached over HTTPS through the gateway in `live` mode only; `make up` starts in `fake` mode, and `make up-replay` answers from the recordings |
| prometheus, grafana | profile `observability`, started by `make obs`; ports 9090 and 3001 on 127.0.0.1 | their publishers' pinned images, never part of Verve's; Prometheus scrapes the API and the worker with `METRICS_TOKEN`; Grafana provisions three dashboards from `infra/grafana/` |
| k6 | profile `load`, run once per scenario by `make load` (`infra/compose.load.yml`) | its pinned image on the stack's network; the overlay turns the API's and the worker's telemetry off, as in production |
| Langfuse | outside the stack, optional | spans exported over OTLP/HTTPS only when all four `LANGFUSE_*` settings are set; the browser tests use a stand-in receiver (`infra/compose.e2e-trace.yml`) |

## Backend
### Modular monolith (ADR 001)
The API is one deployable organised as modules. Each module owns its tables, schemas, service
functions and router, and other modules use it only through its service functions, so a business
rule exists in exactly one place. REST routers and the copilot's tools, and later the MCP server,
all call the same services.

```
backend/src/verve/
  main.py          create_app(): middleware, error handlers, routers, lifespan
  cli.py           verve serve | worker | migrate | openapi | seed | users set-password
                   | db bootstrap | db preflight | payroll check-rules | knowledge reindex
                   | copilot recover | probe memory | analytics check
  core/            cross-cutting building blocks (below)
  jobs/            the job queue's tasks and schedules, the outbox relay and `verve worker`
  ai/              llm/ the gateway, its providers, quotas, budgets, ledger and recordings;
                   prompts/ the prompt files; rag/ search, abstention, answers and their stream;
                   text/ the bge token counter, the sentence splitter and the date rules;
                   copilot/ Vera's graph, its runtime, runs, events, streams, proposed actions
                   and the Inspector; tools/ the tool registry and its 34 tools; guardrails/
                   the checks on every sentence, the screen on every message, and the
                   injection checks and guard for resumes; recruiting/ resume parsing, rubric
                   drafting, screening, quote verification, blind redaction, the swaps and
                   statistics of the fairness audit; analytics/ the catalogue, the SQL
                   validator and executor, charts and the prebuilt dashboards
  modules/
    system/        health and meta endpoints
    identity/      sign-in, sessions, password change, user administration
    org/           people, departments, locations, private records, pay, transfers, exits, org tree,
                   the grade ladder
    audit/         the audit log, its verification and per-person timelines
    dashboard/     the Command Center summary
    time/          attendance, clocking in and out, corrections, holidays
    leave/         leave types, the ledger, requests, the preview, availability
    approvals/     the approval engine, the inbox, impact briefs and reminders
    payroll/       salary structures, the rules files, the pure engine, runs, the compute job,
                   anomalies, four-eyes finalize, payslips, bank-account changes
    performance/   review cycles, goals and key results, reviews, the 9-box
    comms/         announcements, their audiences, the publisher, reactions
    files/         uploads judged by their content, the PostgreSQL file store, downloads, the
                   text-extraction child process
    recruiting/    job openings and their approval, candidates and applications, the pipeline and
                   its transition table, resumes, interviews and invites, scorecards, offers and
                   letters, the public careers API; screening rubrics and their approval,
                   screening batches and their job, blind mode, fairness audits and their job
    onboarding/    checklist templates, checklists and their tasks, the hire, offboarding,
                   reminders
    knowledge/     policy documents, versions and audiences, uploads, the parser child process,
                   chunking with contextual headers, ingestion and its progress
    analytics/     Ask your data, the dashboards, the questions log and pins
    events/        the transactional outbox
    notifications/ in-app notifications, email preferences, the mock email outbox, the stream
    admin/         the jobs and email outbox views for admins
  seed/            the deterministic demo company
  ops/             database bootstrap, migrations, preflight checks, password maintenance
backend/migrations Alembic (async): tables, hierarchy and audit triggers, RLS policies
```

### Building blocks in `core/`
| Block | Behaviour |
|---|---|
| Settings | pydantic-settings with a profile: `dev`, `test`, `demo` or `prod`. `demo` and `prod` refuse to start without a database URL |
| Logging | structlog JSON lines with `request_id`; sensitive keys, URL passwords, bearer tokens, JWTs, access tokens and email addresses are redacted before a line is written |
| Errors | every error is an RFC 9457 `application/problem+json` body: `type` (`urn:verve:problem:<slug>`), `title`, `status`, `detail`, `instance`, `request_id`, and `errors[]` for validation. Unexpected errors return a generic 500 and are logged with their stack trace, never returned |
| Middleware | a request id on every request and response (`X-Request-ID`), one access-log line per request, security headers (`nosniff`, no referrer, no framing, a deny-all content security policy, HSTS in deployed profiles), and body limits: a body over its route's limit (6 MiB on upload routes, 1 MiB elsewhere) is refused with `413 payload-too-large` before it is read |
| Clock and ids | see [Determinism](#determinism) |
| Database | an async SQLAlchemy engine over psycopg 3 with pre-ping and short timeouts, and one transaction per request |
| Redis | optional; a connector that reports `ok`, `error` or `disabled`, and counters that fall back to memory when Redis is unreachable |
| Broker | sends tiny realtime events (such as "notification 42 for user 7", or "run R has a new event") to a user's open streams in whichever API process holds them: Redis pub/sub when Redis is configured, otherwise PostgreSQL `LISTEN`/`NOTIFY` on a direct connection, and in memory in tests |
| Working days | half-day slots and the working-day calculator (weekends and an office's holidays skipped), as pure functions |
| Security | Argon2id password hashing, access and refresh tokens, the signed client IP (see [Identity and sessions](#identity-and-sessions)) |
| RLS context | sets each transaction's user, employee and role for row-level security (see [Permissions and row-level security](#permissions-and-row-level-security)); Vera's tool calls run in the asker's own context, on the `agent` channel and with the run's id |
| HTTP contracts | cursor pagination, `ETag` / `If-Match` on updates (`428` without it, `412` when stale), `Idempotency-Key` on creates (a retry replays the first response; another body with the same key is a `422`; the stored request hash is an HMAC keyed from the app's secret, so a body's sensitive fields can't be recovered from it) |

### Determinism
Reproducible tests need reproducible time and ids, so application code never reads the system
clock or the database's `now()` directly.
- `Clock` has `now()` and `today()` (in the company's time zone, Asia/Kolkata). `SystemClock`
  is the real clock. `FrozenClock` starts at a fixed anchor date and moves forward by one
  millisecond on every read, so timestamps stay ordered and identical from run to run.
- `IdFactory` makes UUIDv7 ids (ADR 013) from the clock and a random source. With a frozen clock
  the random source is seeded, so the same run produces the same ids.
- The clock is frozen in the `test` profile and when model calls are recorded or replayed. The
  anchor date is fixed in `evals/anchor.yaml`. Development and the live demo use today's date.
- Vera's leases, heartbeats and recovery read real time (a frozen clock would never let a lease
  expire), and a run's active time reads the `Ticker`, like quota windows and retry waits.

### Identity and sessions
- **Passwords** are hashed with Argon2id after Unicode NFKC normalisation, and are 15 to 128
  characters long. Checking an unknown email costs as much as checking a real one, so response
  times do not reveal who has an account. Users change their own password (`POST /auth/password`,
  which ends their other sessions); an operator sets one with `verve users set-password EMAIL`,
  which reads it from standard input. The seeded people have no password.
- **Access tokens** are HS256 JWTs valid for 15 minutes, checked without a database call. They
  carry the user, the role, the employee and the session.
- **Refresh tokens** are random 256-bit strings; only their SHA-256 hash is stored. Every refresh
  rotates the token. The same token presented again within 30 seconds gets the same successor
  (an HMAC of the old token), so parallel refreshes from several tabs all succeed; presented
  later, only a stolen copy could be using it, so the whole session is revoked. Sign-out,
  deactivation and a password change revoke sessions as well.
- **Demo personas.** In the `dev`, `test` and `demo` profiles five seeded people can sign in from
  a role picker without a password: Priya (employee), Arjun (manager), Meera and Rohan (HR) and
  Kabir (admin). In `prod` persona sign-in answers `404`.
- **Limits.** Password sign-in allows 5 attempts a minute per client IP. After 10 failures in an
  hour an account locks for 1 minute, doubling with each further failure up to 60 minutes.
  Persona sign-in allows 30 a minute per IP and never locks anything. Limits answer `429` with
  `Retry-After`.
- **Client IP.** The web server tells the API the browser's address in `X-Verve-Client-IP`,
  signed with `BFF_SHARED_SECRET` (HMAC-SHA256 over the address and a timestamp, valid for 60
  seconds). The API trusts the address only when the signature verifies.

### Permissions and row-level security
Two independent checks guard every request (ADR 003):
1. **In code**, each route declares the permissions it needs, from a fixed table of what the
   `employee`, `manager`, `hr` and `admin` roles may do.
2. **In the database**, every transaction begins by setting the user, employee and role with
   `set_config(..., true)`. The settings last only for that transaction, so a pooled connection
   never carries one user's identity into another request. PostgreSQL policies on every protected
   table read them through small `SECURITY INVOKER` functions, and a transaction without a
   context sees no protected row at all.

| Data | Who can read it |
|---|---|
| Directory: names, titles, departments, locations, work email | everyone signed in |
| Private record: personal contact, date of birth, address, emergency contact, masked bank account and PAN | the person, their managers up the reporting line, HR and admins |
| Job history | the person, their managers up the reporting line, HR and admins |
| Pay history | the person and HR; an admin only through a break-glass read that states a reason and is audited |
| Attendance, corrections, leave requests, balances and the ledger | the person, their managers up the reporting line, HR and admins |
| Who is out and when (availability) | everyone signed in; never the leave type, reason or balance |
| Approvals | the person who asked, the approver, HR and admins; a proposal of Vera's only the person who asked for it |
| Notifications and email preferences | the user alone |
| Audit log | HR and admins, except the 9-box events about themselves |
| Mock email outbox | admins |
| Policy documents, their versions and passages | everyone signed in, for a listed document whose audience includes them, its published versions and their published passages; HR and admins every document, version and passage, drafts and archived ones included |
| Stored answers to policy questions | the person who asked, alone (HR and admins included) |
| Model-call log | HR and admins |
| Vera's conversations, runs, their events and proposed actions | the person who asked, and admins; the API shows admins runs (never conversations), with pay details masked, and never lets them decide, resume, cancel or delete one |
| Feedback on Vera's answers | the person who gave it, HR and admins |
| Resume profiles and injection checks | whoever may read the resume |
| Screening rubrics, batches, screenings, their scores and evidence | HR, admins and the job's hiring manager; never an interview panelist |
| Fairness audits and their pairs | HR and admins |
| Questions asked of the analytics views | the person who asked, HR and admins |
| Pinned answers | their owner |
| The analytics views | only through `verve_analytics`, scoped by their own policies (see [Analytics](#analytics-adr-017)) |

"Managers up the reporting line" is one indexed lookup in `reporting_closure`, a closure table
that a trigger keeps in step with each employee's manager and that refuses cycles. Row-level
security is enabled but not forced, because the owner role must be able to restore a backup; the
API runs as `verve_app` and refuses to start as a role that is a superuser, bypasses row-level
security or owns a protected table. Some steps need wider rights than the user's role, such as
revoking another user's sessions after an admin deactivates them; they run as the database role
`system` for that step only, after the service has checked the user may take it. Every change of
state of leave and approvals works this way: the runtime role can create a request but never
approve, cancel or rewrite one directly, so each change passes the service's checks and state
machine.

### Organisation
- **People** have a public record in the directory, a private record and an effective-dated job
  and pay history. Hiring, transfers and exits each write the history and the audit log in one
  transaction. A person who manages others or heads a department cannot leave until that is
  handed over, and someone leaving can't take on new reports or a department. Transfers take
  effect from today or an earlier date.
- **People and their users stay in step.** An exit dated before today deactivates the
  person's user and ends their sessions at once. Someone leaving on a later day is on notice and
  keeps signing in through their last working day; the exits job turns sign-in off that night.
  A new work email becomes the sign-in email. HR may not change users directly, so these
  steps run as `system` once HR's change has been allowed.
- **There is always an admin.** Changes that could remove an admin lock the active admins' rows
  first, refuse to take away the last one, and re-read the acting admin's own row, so an admin
  who was demoted or deactivated can't spend the rest of their access token changing users.
- **Search** combines trigram similarity (names, codes, emails) with full-text search (names,
  titles, skills), with cursor pagination. The directory shows current staff unless a status
  filter asks for leavers.
- **The org chart** is read from the closure table, from any person down to a requested depth,
  without recursive queries.

### Audit log
Every change writes an audit row in the same transaction: who (user and channel), what (action,
entity, before and after, with secrets and unmasked identifiers left out), and the request id. A
change Vera makes for someone carries the channel `agent` and the run's id.
Rows are chained when their transaction commits: a deferred constraint trigger takes a lock,
reads the head of the chain and stores `hash = sha256(previous hash || canonical row)`. The
runtime role may insert only its own columns and never update or delete, and `GET /audit/verify`
recomputes the chain and names the first row that does not match. It runs as the system,
because a reader can't see every row: a restrictive policy hides the 9-box events about the
reader, since nobody may see their own placement. A person's timeline
(`GET /people/{id}/timeline`) is built from the same log.

### Time, leave and approvals
- **Attendance** is one row per person per day, in their office's time zone. Clocking in from
  two tabs at once records one row; the second gets `409 already-clocked-in`. A day worked for
  under four hours is a half day. A punch still open at midnight is closed by a nightly job as
  `needs_regularisation`, and a correction goes through an approval before it rewrites the day.
- **Holidays** are kept per office and year. Optional holidays are shown, and count as working
  days.
- **Balances are never stored.** Every change of a balance is an entry in `leave_ledger`, which
  the runtime role may insert into but never update or delete, and a balance is the sum of a
  person's entries for one leave type: accruals and opening balances add, approved leave and the
  year-end expiry subtract, cancellations give back, HR adjustments go either way. Partial unique
  indexes make the accrual and expiry jobs safe to run twice. Property tests replay 1,000 random
  histories and check that the sum stays exact and never drops below zero for a type that does
  not allow it.
- **One change of a person's leave at a time.** Applying, deciding, cancelling and adjusting all
  lock the person's row in `leave_locks` first, then check the balance less pending requests, so
  two requests can't spend the same days. The locks are always taken in the same order (balance,
  approval, request), so a cancellation and a decision at the same moment never deadlock.
- **The database refuses overlapping leave.** A request covers a range of half-day slots, stored
  as an `int4range`, and an exclusion constraint forbids two pending or approved requests of one
  person whose ranges overlap; a morning and an afternoon request on the same day both fit. The
  service checks first, so the usual answer is a clear `409 leave-overlap`; the constraint is what
  keeps requests sent at the same moment safe (of 20 sent at once, exactly one succeeds).
- **The preview** works out the working days, the holidays and weekends skipped, the balance
  before and after, overlaps with the person's own leave and who in the team is already out,
  without writing anything. Applying runs the same checks while it holds the lock.
- **Availability** is the public side of leave: who is out and when, with no leave type, reason or
  balance, written in the same transaction as every change of a request. The team calendar, "who
  is out" and the choice of approver read it.
- **A request's life.** Pending, then approved or rejected; cancelled while it has not started
  (approved days go back); once approved leave has started, the rest can be withdrawn and the
  unused days return. Approved leave marks the attendance days `on_leave`.
- **One approval engine** serves leave and attendance corrections. The approver is the person's
  manager; when the manager is on approved leave that day, has left, or cannot approve, it is the
  manager's manager; otherwise HR decides as a group. Nobody decides their own request. A
  decision needs `If-Match`; a bulk decision runs each item in its own transaction and reports
  each result. Decisions are due within 48 hours, with an hourly reminder job that writes at most
  one reminder per approval a day. Each leave approval comes with an impact brief computed by
  code: who else in the team is out on those days, the team's coverage on each day, and the
  balance and policy checks.
- **Vera's proposals are approvals too**, of kind `agent_action` (every other approval is of kind
  `business`), with the subject `agent_action` and the approver rule `requester`: the approver is
  the person who asked, the one case where someone confirms their own request, which a CHECK
  allows for this kind only. They are due in 24 hours, reminders skip them, and they carry no
  impact brief, since the action's preview is its brief. HR and admins read every business
  approval but no longer other people's proposals. Since everyone may have proposals to decide,
  everyone signed in has an inbox, and the engine decides who may decide each approval.

### Payroll (ADR 012)
- **Rules are data.** Each financial year has one rules file
  (`modules/payroll/rules/FY2026-27.yaml`): the provident fund ceilings by date, state insurance,
  professional tax by state, the income-tax slabs, rebate, surcharge and cess, the rounding of
  each component and the anomaly thresholds, each with the official source it comes from. The API
  and the worker check every file when they start and refuse to start with an invalid one, so a
  bad file stops a deploy rather than a payroll run. `verve payroll check-rules` runs the same
  check, and `GET /payroll/rules/{fy}` shows a file with its sources. A file's version is its year
  and a hash of its content, and every run and payslip records the version it was computed with.
- **The engine is pure.** `modules/payroll/engine/` holds functions of their inputs, in `Decimal`
  only: no database, clock or logging. It splits CTC by the salary structure for each part of the
  month a pay revision was in force, counts loss of pay from attendance and unpaid leave, prorates
  by working days, works out provident fund, state insurance, professional tax and the month's
  income tax from a projection of the year, and writes each payslip line with the basis it was
  computed from. The same inputs always give the same payslip, to the paisa. Thirteen golden
  payslips worked out by hand and property tests over random inputs check it. A language model
  may later explain a payslip; it never computes one.
- **A run's life.** `draft → computing → computed → in_review → finalized → paid`, and from
  `in_review` back to `draft`; any other step is refused (`409 payroll-run-state`). Each step locks
  the run's row, moves its `version` on and is audited.
- **Compute is a job.** Asking for a compute records `payroll.compute_requested` with a new compute
  token, and a consumer in the worker loads everyone's inputs with one query per table, runs the
  engine in memory and replaces the run's payslips, lines, totals and anomalies in one transaction,
  only while its token is still the run's: a newer compute always wins over an older one. Progress
  is saved every 50 people and announced on HR's realtime streams with only the run's id, and the
  page fetches the run again. A thousand people take under five seconds, and recomputing gives the
  same rows.
- **Anomalies** are eight checks, each with a severity: net pay changed by more than 20% without a
  pay change, net pay not positive, more than five days of loss of pay, a jump in tax, a change of
  state-insurance cover, no bank account, records outside the person's employment, and inputs the
  engine refused. HR accepts one with a note, and a run with an open high anomaly cannot go to
  review. A recompute keeps an acceptance while the anomaly's numbers stay the same, and marks the
  ones no longer raised as fixed.
- **Four eyes.** Submitting a run for review opens an approval. The HR user who finalizes it, on
  the run's page or in the approvals inbox, is neither the one who asked for its latest compute nor
  the one who submitted it (`403 four-eyes`), and a CHECK holds the same rule in the table. Admins
  never finalize, and reminders go only to the HR users who may decide.
- **Final means final.** Once a run is finalized, triggers refuse every insert, update and delete
  of its payslips, lines, totals and anomalies, from a system block and from the schema owner too
  (SQLSTATE `VR001`, `409 record-final`). A finalized run may only move to paid, a paid run never
  changes, and no final run is deleted.
- **Who sees pay.** HR sees every run and payslip. People see their own payslips once a run is
  final, and managers never see their reports' pay. Run totals and anomalies stay HR's, because the
  sums of a small department would reveal pay. Admins read a payslip only by giving a break-glass
  reason, which is audited. Row-level security holds each rule again.
- **Bank-account changes.** A person asks for a new account; only its masked form is stored (the
  idempotency record keeps a keyed hash, which can't be reversed without the app's secret), and
  HR decides in the approvals inbox. One change may be pending per person, and approving it
  updates the private record in the same transaction.
- **Salary structures** are templates: basic as a share of CTC, HRA as a share of basic, whether
  the employer's provident fund is inside CTC, and the special allowance as what is left. One
  structure is the default, and a pay revision names its structure or uses the default.

### Performance and announcements
- **Grades** form a ladder with ranks. While the ladder has rows, people can only be given its
  grades, and a move between two ranked grades is recorded as a promotion or a demotion.
- **Review cycles** cover half a year (H1 or H2). Activating a cycle creates, in one transaction,
  a review for every active person with their manager as reviewer (HR reviews people with no
  manager); closing it stops submissions.
- **Reviews** go from the person's own assessment to the reviewer's (a rating from 1 to 5 and a
  text), then are completed; CHECKs tie each field to the review's status.
- **Goals** have key results that move from a start value to a target. Progress is worked out
  when read and never stored.
- **The 9-box** places a person at a performance and a potential, 1 to 3 each, for a cycle.
  Managers place their reporting subtree and HR everyone; nobody sees or places themselves, which
  row-level security holds too. Every placement is audited with its before and after.
- **Announcements** are Markdown posts for everyone, some departments or some offices, written as
  drafts and published at once or scheduled; a job publishes due posts every five minutes. At most
  one published post is pinned, which a partial unique index guards. Important posts notify their
  audience once. Reactions are private: people see counts and their own reaction, never who else
  reacted.

### Recruiting, careers and onboarding (ADR 016)
- **Job openings** (requisitions) are drafted by a hiring manager or HR and approved by HR through
  the approvals engine (another HR user decides HR's own), then open, on hold or closed; closing
  can reject the candidates left. Approved openings are readable by everyone; drafts only by
  their hiring manager and HR.
- **Applications** move through one transition table (Applied, Screening, Interview, Offer, Hired,
  and Rejected or Withdrawn with a reason code of its own family). The API checks each move and
  offers only the moves it would allow; a database trigger refuses any other change of stage
  (SQLSTATE `VR002`), and only the hire reaches Hired. Every move is a row in
  `application_moves`, audited.
- **Who sees a candidate.** Row-level security gives HR and admins every application; a hiring
  manager those of their own openings; anyone else only an application they sit on an interview
  panel for. Scorecards are their writer's: the others of an application appear only once the
  reader's own seat is submitted, HR and admins included. Offers are HR's alone.
- **Interviews** notify their panel, and the candidate's email in the outbox carries an iCalendar
  block (`METHOD:REQUEST`; `METHOD:CANCEL` when cancelled; the `SEQUENCE` rises on every change).
- **Offers** take their terms from the opening unless HR changes them, and their letter is written
  from a Markdown template with every merge field escaped. One live offer per application; a sent
  letter never changes, which a trigger holds. Pay never enters the audit log.
- **The hire** runs in one transaction from an accepted offer: the employee and their user (no
  password yet), a pay revision from the offer's CTC, the private record with the candidate's
  email, the onboarding checklist, the application at Hired and the opening's count (closed when
  it is filled). A failure at any step leaves none of it, and the same `Idempotency-Key` replays
  the answer.
- **Uploaded files** are judged by their bytes, never their name: a PDF needs its header and
  end-of-file marker, a DOCX must open as a ZIP within limits on entries, size and compression,
  with no macros and no document type declarations. Files are stored once per SHA-256 in
  `files`, which only the `system` context reads, after the caller's access to the owning resume
  was checked; downloads are always attachments with `nosniff` and a sandboxing content security
  policy. A nightly job deletes files nothing has pointed to for a day.
- **Resume text** is read by a background job that runs `python -I -m
  verve.modules.files.extract_child` with the bytes on stdin and a minimal environment, under a
  10-second wall clock (its process group is killed) and CPU and memory limits, outside any
  database transaction. Encrypted, unreadable, image-only and slow files are a status on the
  resume, never an error, and the worker goes on.
- **The careers API** is public: open jobs and their descriptions, nothing internal, and an apply
  route that counts every request against limits per client address, per job and per email
  address, drops a filled honeypot field silently, answers a repeat like a new application, and
  with `CAREERS_SANDBOX` on accepts only addresses at the reserved example domains.
- **Checklists** come from templates (company-wide, then by department, by employment type, or
  both) on a hire or when people are added, and on an exit, with each task's due date counted
  from the joining or the last working day. A task's owner (a named person, HR, the admins for
  IT) or HR completes it; a daily job reminds owners of overdue tasks once a day. An exit is
  refused while the person is hiring manager of an unfinished opening, and the night after the
  last working day the exits job turns the leaver's sign-in off and completes the checklist's
  access task in the same transaction.

### AI layer (ADR 006, ADR 009)
From v0.6 Verve answers questions about its policies. No model runs inside Verve's processes:
every call goes to a hosted API through one gateway, and the policy library, search and answers
are ordinary modules on top of it.

**The gateway** (`ai/llm/`)
- **One way to a model.** `Gateway` is the only code that talks to one: `complete`, `stream` and
  `structured` for chat, `embed` and `rerank` for vectors and scores. A caller names the purpose
  (`answer`, `rewrite`, `ingest`, `retrieve`, `ground`; for Vera `route`, `plan`,
  `specialist`, `synthesize` and `verify`; for recruiting `parse`, `screen` and `guard`, and for
  analytics `sql`), a tier or a pinned model, the prompt and a budget
  class (`interactive`, `background` or `eval`). The gateway checks the budgets, picks
  the model, waits for quota, calls, retries, fails over, validates, records and writes the usage
  row. Callers never see a provider: they degrade on `QuotaExhausted`, `BudgetExceeded`,
  `ProviderUnavailable` and `ModelOutputError`. A missing recording, a broken prompt and a
  missing fake script always propagate, because they are mistakes, not outages.
- **Providers.** Groq serves chat through its OpenAI-compatible API, and Cloudflare Workers AI
  serves embeddings (`@cf/baai/bge-small-en-v1.5`, 384 dimensions, CLS pooling) and rerank scores
  (`@cf/baai/bge-reranker-base`). Both are reached with `httpx`, without an SDK, and a provider
  makes one attempt per call: retrying is the gateway's job. The fake provider stands in for all
  three without an account: chat that quotes the best-matching sentences of its sources, vectors
  that hash words into 384 dimensions, and a score from word overlap. Tests always use it.
- **The registry** (`ai/llm/models.yaml`, checked at startup) lists the providers and the models
  with their limits (and where and when those were read), capabilities, neuron rates and prices;
  the tiers (`fast` and `strong` for chat, `embed`, `rerank`, `guard` and `safety`; the guard and
  safety models are listed with their limits but stay disabled until they are enabled, and a call
  to a tier with no enabled model is `ProviderUnavailable`, which the resume check answers with
  its heuristics alone); the share of each daily limit kept for interactive calls; and the
  timeouts, retries and breaker settings.
- **Quotas.** Per model, requests and tokens a minute are sliding 60-second windows (a log of
  reservations, so no 60-second window ever holds more than the limit) and requests and tokens a
  day are counters of the UTC day; Workers AI also counts the account's neurons of the day.
  Background and eval calls together stop at 60% of each daily limit, so people can still ask
  after a long ingestion. A reservation takes from every window at once or not at all; the
  windows live in Redis when it is configured (one Lua script per take) and in the process
  otherwise. Groq's rate-limit headers can lower a limit for the process, never raise it. A wait
  that fits the call's deadline is slept; a longer one moves to the tier's next model, and when
  none fits, `QuotaExhausted` comes at once with the shortest wait.
- **Retries, failover and breakers.** A 429 whose `retry-after` is short and fits the deadline is
  retried on the same model; a longer one moves to the next. A 5xx, a timeout, a lost connection
  or an empty answer backs off with full jitter and is retried at most twice before moving on. A
  400, 413 or 422 fails at once, refused credentials park the provider for 5 minutes, and a 404
  disables the model for the process. A breaker per `(provider, model)` opens after 5
  consecutive failures, lets one probe through after 30 seconds and closes when it succeeds, so a
  failing reranker leaves embeddings on the same account alone. A pinned call never moves to
  another model. A stream fails over only before its first piece, and times out when that piece
  takes more than 15 seconds.
- **Structured outputs and tools.** A Pydantic model's schema is made strict and sent as the model's
  response format (or in the system message for a model without strict schemas); an answer that does
  not validate gets one repair call with the errors, and tool calls come back as `ToolCall`s with
  one repair round for bad arguments. Vera's router and planner use structured outputs, and its
  specialists use tool calls: a request carries the assistant's earlier tool calls and the tool
  results in Groq's chat-completions shape, and a recording's digest includes them only when a
  request has them, so every earlier recording keeps its digest. For Vera's specialists, the fast
  tier's models are tried in order of the quota they have left.
- **Prompts are files** (`ai/prompts/<id>.md`): YAML front matter (id, version, tier, purpose,
  variables, description), then `[system]`, `[user]` and `[assistant]` blocks with
  `{{variable}}` placeholders, filled in one pass. Every prompt is checked at startup, a request
  names the version it expects, and the SHA-256 of the file is recorded with every call and is
  part of its recording's digest, so a changed prompt needs new recordings.
- **Budgets.** An answer may make 2 chat calls of 6,000 tokens in all within 30 seconds. A
  person's chat tokens per UTC day are capped by `AI_DAILY_BUDGET_USER_TOKENS` (60,000 by
  default), and everyone's interactive tokens by `AI_DAILY_BUDGET_GLOBAL_TOKENS` when it is set
  (120,000 by default in the demo profile). A call that would pass one raises `BudgetExceeded`,
  with the time to the next UTC midnight for the daily ones. Embeddings and scores do not count.
  Vera's runs have budgets of their own (see [Copilot](#copilot-adr-004-adr-005)), and the daily
  ones apply to them too.
- **The usage ledger** (`ai.llm_calls`) has one insert-only row per call, replayed and fake ones
  included, with the run's id for a call of Vera's: the purpose, the tier and the model that served,
  the mode and what it did with the recordings, the prompt's id, version and digest, the budget
  class, the tokens (and the texts or pairs and the neurons of an embedding or a score), the
  latency, the retries, the failover and the outcome. It never holds a prompt or an answer. The
  gateway writes each row after the call in a system transaction of its own, and a failed write
  never fails the call. The daily budgets and the AI usage card (`GET /admin/ai-usage`, for HR and
  admins) read it, and the nightly prune deletes rows after 90 days.
- **Embeddings, scores and the cache** (ADR 006). A question is embedded with bge's instruction
  prefix and a passage as it is, at most 32 texts a call; vectors are stored under
  `@cf/baai/bge-small-en-v1.5:cls`, the model with its pooling. The reranker scores at most 20
  passages a call, and its raw scores pass the transform the registry names (`sigmoid`) into 0
  to 1. Token counts come from `ai/text/tokens.py`, which reproduces bge's WordPiece tokenizer
  over a vocabulary shipped as hashes; they size passages, refuse a text over the model's 512
  tokens and price each call in neurons before it is made. The embedding cache
  (`ai.embedding_cache`) keeps each vector a live provider made under the model and the SHA-256
  of the exact text sent, so seeding and ingesting again never pay twice; only the system context
  reads or writes it, because it holds vectors of restricted passages.
- **Record and replay** (ADR 009). `LLM_MODE` is `live`, `record`, `replay`, `replay_or_record`
  or `fake`. Recordings live in `evals/cassettes/<suite>/`, found by the SHA-256 of each call's
  canonical request: one file per chat call, one line per embedded text or scored pair. A
  request's `replica` (which repeat of an otherwise identical request it is, such as the fairness
  audit's no-swap control) is part of the digest only when it is above 0, so a repeat is recorded
  apart and every earlier digest stays the same. The three
  recording modes freeze the clock at the anchor date, so every request is the same on every run;
  quota windows, breaker timers and retry waits still read real time (`Ticker`). In `replay` a
  call without a recording raises `CassetteMiss` with its digest and, for chat, a diff against the
  nearest recording. In the `test` profile the gateway never opens a network connection, whatever
  the mode says.
- **Fault injection.** Tests hand faults to `Gateway.fake`, and development reads `LLM_FAULTS`
  (such as `rerank:500;chat.strong:429:5`): a 429, a 500, a timeout, a slow first token, an empty
  or invalid answer or an unreachable provider, for one operation, tier, model or provider. The
  settings refuse it outside the `dev` and `test` profiles.

**The policy library** (`modules/knowledge/`)
- **Documents and versions.** A document is a policy with a stable key (`leave-policy`), a
  category, an owner and an audience: roles, departments and offices, each list empty for
  everyone. A version is an upload of its file: a draft, then published, then superseded by a
  newer one, or archived with its document. A document has one draft at a time and one published
  version per effective date. A published version is searched from its effective date: published
  ahead of it, it is scheduled, and the version in force on a day is worked out when search runs,
  so a daily job at 00:25 only tidies the statuses. Once a version is published, what was uploaded
  and read never changes (SQLSTATE `VR001`). HR and admins (`knowledge.manage`) upload, edit,
  publish and archive; a published policy is archived, never deleted.
- **Uploads** are PDF, DOCX, Markdown or plain text of at most 5 MiB, judged by their bytes and
  stored in the file store (ADR 016). An audience change reaches the passages of every version in
  the same transaction.
- **Ingestion** is the job `knowledge_ingest`, the consumer of `document.uploaded`. Each step is
  its own system transaction, and after each commit `knowledge.progress` goes to the uploader's
  and the library managers' streams: parsing, chunking, embedding, then indexed, or failed with a
  reason a manager can act on. The run's start time is its token, so a discarded version or a
  newer run stops an older one, and a repeated delivery of a finished version does nothing.
- **Parsing** happens in a child process, `python -I -m verve.modules.knowledge.parse_child`,
  with no transaction open: its environment holds only `PATH`, its process group is killed after
  30 seconds, and it limits itself to 30 seconds of CPU and, on Linux, 512 MiB of address space;
  its answer is at most 2 MiB, and it reads at most 60 pages and 300,000 characters. PDFs are read
  with PDFium (headings by font size or section number, running heads and footers dropped; PDF
  text has no tables), DOCX files with the standard library (styles, numbering and tables; a
  DOCTYPE or an entity is refused) and Markdown and text line by line. The result is the
  canonical text, the blocks joined by a blank line, with each block's offsets in it; passages,
  the viewer and citations all point into that text. An image-only PDF fails as needing text
  recognition, which Verve does not do.
- **Chunking** is deterministic. Blocks fall into sections by their headings. A passage's body
  aims at 350 to 400 bge tokens, and header and body together never pass 440. Neighbouring
  passages of a section share one sentence (at most 60 tokens). A list or a table stays whole when
  it fits; otherwise a list is split between items and a table between rows, each part after the
  first repeating the table's header row unless that row alone passes 100 tokens. A section's last
  passage under 80 tokens joins the one before it when the cap allows.
- **Contextual headers.** Every passage starts with where it comes from, such as "Leave policy
  (v2, effective 1 April 2026) › 6. Earned leave › Carry forward", at most 80 tokens. The header
  is embedded with the passage and weighted above the body in full-text search, so a passage that
  never names its policy is still found by the policy's name.
- **Embedding** goes through the gateway in batches of 32, as `background` calls. A refusal
  (quota, budget, provider) stops embedding but not ingestion: the version is indexed for keyword
  search, and the job `knowledge_embed` (every 10 minutes) embeds up to 256 waiting passages at a
  time once the provider answers. `verve knowledge reindex` clears the vectors of any other
  embedding model, and the same job makes them again.

**Search** (`ai/rag/`)
- **Two stages, fused.** `retrieve` searches the versions in force on the company date, the
  vector and keyword stages at the same time, each in its own transaction in the asker's context.
  The vector stage embeds the question and takes the 30 nearest passages by cosine distance from
  the HNSW index, with `hnsw.ef_search = 100` and iterative scans (`relaxed_order`) set for the
  transaction, so row-level security hiding most passages still leaves 30 visible ones; only
  vectors of the current embedding model are compared. The keyword stage joins the question's
  words with OR through `to_tsquery('english', …)` (a bind value, word characters only) and ranks
  the matches with `ts_rank_cd`. Reciprocal rank fusion (k = 60) merges the two lists, the
  reranker reorders the first 20, and the first 5 become the sources, at most 2 from one section of
  one version.
- **Abstention.** Each retrieval mode scores on its own scale, so each mode and model has its
  own threshold τ in `ai/rag/calibration.yaml`, tuned on the RAG dev split by `verve-eval
  calibrate`. A question whose best score is under τ, or that found nothing, gets the abstention
  without any chat call, in the same words whatever exists: "I can't find that in the documents
  you can access."
- **Degraded modes.** Both stages reranked is `hybrid_reranked`. Without the reranker (failing,
  or off with `RERANKER_ENABLED=false`) the fused order stands (`hybrid_fused`) with its own τ;
  without embeddings the keyword stage is reranked alone (`keyword_reranked`); without both,
  `keyword_only`. Each is reported in the answer's stream, the stored answer and the page.
- **Follow-up questions.** A question that leans on the turn before it (four content words or
  fewer, or a word such as "it" or "what about") is first rewritten to stand on its own by the
  fast tier (`knowledge.rewrite`).
- **The search playground** (`GET /knowledge/search`, `knowledge.manage`) shows what each stage
  found and scored, the selection and the abstention check, without calling a chat model.

**Answers** (`ai/rag/`)
- **The stream.** `POST /knowledge/ask` answers as server-sent events: `retrieval` (how the
  passages were found), a `citation` per numbered source, an `answer.delta` per sentence shown,
  an `answer.withheld` per sentence withheld, and always `answer.completed` last, with a ping
  every 15 seconds while it is quiet. Its rate limit (20 questions per 10 minutes per person)
  answers 429 before the stream starts; once started, a failure ends it with an
  `answer.completed` that says so.
- **Writing.** The strong tier writes from `knowledge.answer`: the sources as numbered
  `<source>` blocks, with their attributes escaped and any `<source` tag inside a passage defused,
  and the instruction to answer in plain sentences from the sources only, each ending with its
  `[n]` citations, numbers quoted exactly, and `NOT_COVERED` when the sources do not answer.
- **The sentence gate.** The answer is checked one sentence at a time before anyone sees it: it
  must cite at least one source and only sources that exist, every number in it must appear in
  the sources it cites, and those sources must support it: the reranker's score of the sentence
  against them, or with the reranker off the share of its words they hold, must reach the support
  threshold. A sentence that fails is withheld, and the answer says one was. Each citation carries
  the source's sentence that best matches, which the page highlights at "Open at passage".
- **When the model cannot answer** (out of quota, over a budget, unreachable), the sources found
  stand as the answer with a message that says why. A model that answers `NOT_COVERED`, or whose
  every sentence was withheld, gives the abstention.
- **Stored answers** (`ai.rag_answers`) keep, in the asker's context, the question and its
  rewrite, what each stage found, the sources, the sentences shown with their citations, how each
  sentence was checked, the abstention and its threshold, what was degraded, the model and prompt,
  the tokens and times, and the asker's feedback (helpful or not, and why). Only the asker reads a
  row: nobody reads another person's questions, HR and admins included.

**Who reads which policy**
- Row-level security decides what search can find. HR, admins and the system read every
  document, version and passage, drafts and archived ones included. Anyone else signed in reads a
  listed document whose audience includes them (each non-empty list of roles, departments and
  offices must match), its published versions, and their published passages.
- Passages carry copies of their document's audience (`acl_roles`, `acl_departments`,
  `acl_locations`) and of their version's `published` flag, so the passage policy reads no other
  table and the HNSW and GIN scans filter without a join. Only the system writes passages:
  ingestion adds them, and publishing, archiving and audience changes rewrite the copies inside a
  system block, in the same transaction, after the caller's permission was checked.
- A transaction with no context reads no document, not even one meant for everyone.

### Copilot (ADR 004, ADR 005)
From v0.7 Vera answers questions across the modules and prepares changes for the person who
asked to approve. Its graph, runs and streams are in `ai/copilot/`, its tools in `ai/tools/` and
its checks in `ai/guardrails/`. Every model call it makes goes through the gateway, and every
read and write goes through the modules' services as the asker.

**The graph** (`ai/copilot/graph.py`)
- **Nodes and edges.** `load_context → guard_in → route`. `route` leads to `respond_direct`, to
  one `specialist`, to `knowledge`, to `plan`, or to `degraded`; `plan` fans out up to three
  tasks with `Send`, each to `specialist` or `knowledge`, and `synthesize` follows once all of
  them have finished. A direct answer and a synthesized one both pass `verify`, which ends the run
  or, when something was proposed, leads to `stage_proposals → approval_gate → execute →
  confirm` (straight from `approval_gate` to `confirm` when nothing was approved; a replay ends
  at `stage_proposals`). `guard_in` may end the run at `refuse_safely`. Only `approval_gate`
  leads to `execute`, which a test checks on the graph itself. The web app draws the same nodes
  and edges, and a test compares the two.
- **What each node does:**
  - `load_context` reads the asker, the conversation's summary and last turn, the page the
    question was asked on, and a calendar of the next 14 days with the holidays of the asker's
    office, which the planner's, the specialists' and the answer's prompts show so that "next
    Thursday" means one date;
  - `guard_in` screens the message (see the guardrails below): a blocked message goes to
    `refuse_safely`, which says in one sentence what the asker can do instead; a flagged one
    goes on, with a `guard.flagged` event;
  - `route` (fast tier, a structured `Route`) returns the intent, the route (`direct`, `single`
    or `multi`), up to three specialists and the question rewritten to stand on its own, from a
    compact input: the role, the page, the summary, the last turn and the message;
  - `plan` (strong tier, a structured `Plan`) splits a question across areas into up to three
    independent tasks; a longer plan is cut to three, and the cut is recorded;
  - `specialist` (fast tier) is a tool loop of at most three rounds over the tools bound for its
    area: the model's tool calls run in order, their results go back as tool messages, and the
    loop ends when the model answers without a call, after the third round, when a write tool
    returns a proposal, or when an analytics tool answers. There are six specialists: people (with
    performance, onboarding and announcements), time (with approvals), payroll, recruiting,
    analytics and knowledge;
  - `knowledge` makes no model call: it searches the policy library with the question and keeps
    the first three passages with their ids, marked as data;
  - `synthesize` (strong tier, streamed) writes the answer in Markdown from numbered sources (each
    tool fact, each passage, each proposal's summary), and every completed sentence passes the
    answer gate before it is released;
  - `verify` reports the gate's verdicts (the gate has already scored the support of each
    sentence that cites a passage with the reranker, as policy answers do) and sends a run with
    proposals on to staging; it makes no model call;
  - `stage_proposals`, `approval_gate`, `execute` and `confirm` carry proposals through the
    asker's decision (below), and `degraded` answers without the models (below).
- **State.** `CopilotState` is a Pydantic model kept as JSON, never pickled: the run and the
  asker, the day, the page, the message, the conversation's summary and last turn, the screen's
  verdict, the route and the plan, each task's findings (merged in task order, whatever order
  they finished in), the numbered sources, the released sentences, the checks' verdicts, the
  proposals, decisions and results, the usage, the outcome and its notices. The model never sees
  an id from it.

**The runtime and checkpoints** (`ai/copilot/runtime/`)
- **One seam.** Nodes and the state import nothing from LangGraph. The `GraphRuntime` protocol
  (`start`, `resume`, `history`, `fork`) is the boundary, implemented once in
  `runtime/langgraph.py`: a `StateGraph` over a JSON view of the state, `Send` for the fan-out,
  and `interrupt` with `Command(resume=...)` for the approval. Each call to the runtime ends as
  `Finished`, `Interrupted` (with the proposals' ids) or `Cancelled`. The prebuilt agents and
  LangChain's model classes are not used.
- **Checkpoints.** The saver of `langgraph-checkpoint-postgres` writes a checkpoint after every
  node and every fan-out task, before the next one starts, under `thread_id` = the run's id. Its
  four tables are in schema `langgraph`, created by a migration that runs the saver's own pinned
  statements, so the saver never changes the schema at runtime. They have no row-level security,
  because the saver's connections carry no request context: only the checkpoint store
  (`runtime/store.py`) opens them, on a small pool of its own, the application role may only read
  and write their rows, and the API reads a run's checkpoints only after row-level security has
  shown it the run.
- **A step may run twice, safely.** A node that was running when the process stopped runs again
  from its start, and a resumed fan-out runs only its unfinished tasks; `approval_gate` has no
  side effect, and `execute` finds what it already did. Tasks run three at a time, and one at a
  time when the clock is frozen, so recordings replay in a fixed order. The cancel flag is read
  between nodes and between sentences.

**Runs and leases** (`ai/copilot/runs.py`, `threads.py`)
- **Threads and runs.** A thread is a conversation, and each run is one turn of it: the asker's
  message and Vera's released sentences. `POST /copilot/threads` starts a conversation with its
  first run, and `POST /copilot/threads/{thread_id}/runs` adds a turn; a run starts `queued`, and
  a thread has at most one open run, which a unique index holds.
- **Admission.** One `RunSupervisor` per API process claims queued runs, oldest first, with
  `FOR UPDATE SKIP LOCKED`, up to `AGENT_MAX_ACTIVE_RUNS` at once (2 by default). The others
  wait, and their events say their place in the queue and an estimate of the wait.
- **Leases and recovery.** A claimed run holds a lease in the process's name, which a heartbeat
  every 10 seconds moves 30 seconds ahead. At startup, every 15 seconds, and once from `verve
  copilot recover`, recovery marks the running runs whose lease expired as `interrupted`; a live
  lease of another process is left alone, so two supervisors never run one run. The asker's
  Resume queues an interrupted run again, and it continues from its last checkpoint.
- **States.** `queued → running`, then `completed` with an outcome (`answered`, `executed`,
  `rejected`, `partial`, `degraded`, `refused` or `expired`), `failed`, `cancelled`,
  `interrupted`, or `waiting_approval`, which holds no lease and goes back to `queued` once the
  asker has decided. Cancelling is immediate for a queued run, takes effect at the next node or
  sentence of a running one, and for a waiting run cancels its proposals and their approvals too.
- **Who writes what.** The supervisor writes a run's state, events, checkpoints and proposals as
  the system, naming the run. Every tool call and every execution runs as the asker
  (`agent_context`: the asker's role and employee, the `agent` channel, the run's id), so the
  asker's row-level security applies to every read and write the model causes.
- **Summaries and retention.** After each turn a conversation's summary is rewritten without a
  model call: the last six turns, each as its question and the first sentence of its answer,
  capped in length. `verve.prune` deletes conversations untouched for
  `AGENT_THREAD_RETENTION_DAYS` (90 by default) with their runs, events, proposals and
  checkpoints; the records an approved action created stay.

**Events and streams** (`ai/copilot/events.py`, `stream.py`)
- **The event log.** Every event of a run is a row of `ai.agent_events`, numbered from 1 and
  stored before it is sent: `run.queued`, `run.started`, `node.started` and `node.completed`
  (with each model call's purpose, model, prompt id and version, tokens and time),
  `tool.called` and `tool.returned`, `citation`, `answer.delta` (one per released sentence),
  `guard.flagged`, `approval.required`, `action.executed`, `degraded`, `feedback.recorded`,
  `chart` (an analytics answer's question, SQL, chart spec, columns and up to 50 rows, right after
  its `tool.returned`, as sensitive as the result), and the ends: `run.completed`, `run.failed`,
  `run.cancelled` and `run.interrupted`. The events are the run's record: the Inspector reads
  them, and there is no second store of steps.
- **The stream.** `GET /copilot/runs/{run_id}/events` sends the events after `Last-Event-ID` (or
  `?after=`), each with its number as its id, then waits for the broker's `agent.run` signal for
  the run (or a second), which carries only the run's id and its asker. It pings every 15
  seconds, stays open while the run waits for approval, and ends after the run's last event or
  after 10 minutes, when the client resumes from its last id, so a client gets every event once.
- **Masking.** Events that carry pay are marked sensitive. For anyone but the asker, a tool's
  summary of pay reads "Pay details hidden", a sentence citing a payroll source is replaced, and
  a payroll citation is left out.

**Tools** (`ai/tools/`)
- **The registry.** `REGISTRY` holds 34 tools, 30 reads and 4 writes, each declared with `@tool`:
  its name, its specialist, its permission (one of the role table's, or none, when being signed
  in is enough and row-level security decides), its effect, a scope recorded for the MCP server,
  and Pydantic arguments and result that refuse unknown fields. Each tool calls an existing
  service.
- **Binding.** `REGISTRY.bind(principal, specialist)` returns the specialist's tools whose
  permission the asker's role holds, without write tools for a user who is not an employee, and
  the gateway request lists exactly those, so the model never sees another.
- **Calling.** `call_tool` runs each call in its own transaction as the asker and turns every
  failure into a result the model reads: an unknown tool, one not bound for the asker, invalid
  arguments (after the gateway's one repair), "not found" (the same words whether a row is
  missing or out of reach), up to five candidates for an ambiguous reference, or the domain's
  problem. A person is found by code, work email or name over the public directory, and "me"
  means the asker; finding someone never shows that the asker may read their private data,
  which the services decide.
- **Results.** A result's text is compact (codes, dates such as "Thu 29 Oct 2026", amounts such
  as ₹1,23,456, no UUIDs or timestamps), with untrusted text marked as data. Its facts feed the
  numbered sources and the numbers an answer may state, and its provenance keeps digests of the
  arguments and the result. The payroll tools read only the asker's own payslips, never through
  a break-glass read.

**Proposals, approvals and exactly-once execution** (`ai/tools/previews.py`, `execute.py`,
`ai/copilot/actions.py`, `modules/approvals/`)
- **Proposing.** A write tool (`request_leave`, `cancel_leave_request`,
  `request_regularisation`, and `decide_approval` for leave and corrections) returns a
  `ProposedAction`: its arguments, a preview from the module's own dry run (a title, rows before
  and after, flags and notes), the SHA-256 of the preview's canonical JSON, a risk level read
  from the preview (low, medium or high) and a one-line summary. A proposal ends its specialist,
  so no write builds on another unseen.
- **Staging.** `stage_proposals` stores each proposal in `ai.agent_actions`, its id derived from
  the run, the task and its number so that staging again writes the same row, and opens its
  approval of kind `agent_action`, due in 24 hours. `approval_gate` then interrupts: the run
  waits in `waiting_approval`, and `approval.required` carries the cards.
- **Deciding.** The asker decides from the card (`POST /copilot/runs/{run_id}/decisions`, every
  proposal of the run in one batch: approve, edit or reject) or from the inbox (approve or
  reject). Each decision recomputes the preview as the asker, now: when its digest differs from
  the one the asker saw, the new card is stored and sent, the answer is `409 preview-changed`,
  and nothing is decided. An edit is checked by the tool's arguments model, the asker's
  permission and the tool's own checks (`422 action-args-invalid`). Anyone but the asker gets
  404 on both paths, and the table's CHECK allows no other decider. Once nothing is left
  undecided, the run is queued to resume.
- **Executing once.** `execute` calls `execute_action` for each approved action in order, each in
  a transaction of its own as the asker: it locks the action's row, returns the stored result of
  an action already executed or failed, refuses one that the run's own user did not approve, and
  calls the service with the reference `<run id>:<action id>`, which `app.leave_requests` and
  `app.regularisations` keep in a unique column. A cancellation or a decision finds its target's
  current state and answers with it. The domain change and the action's `executed` mark commit
  together, so a crash before the next checkpoint only makes `execute` run again and find them.
- **Confirming.** `confirm` answers from a template with the results ("LV-0042 is waiting for
  Arjun Mehta's approval."); when nothing was approved, it says that nothing was submitted.
- **Expiry.** An hourly job, `verve.agent_expire`, expires proposals whose approval is past due,
  audits each, and completes the run as `expired`. A decision that arrives after the due time
  expires the run on the spot, so nothing older than 24 hours is ever executed.

**Guardrails and the answer gate** (`ai/guardrails/`, `ai/copilot/gate.py`)
- **Numbers.** One normaliser reads ₹, `Rs.` and `INR`, Indian and Western grouping, lakh and
  crore, percentages, trailing zeros and negative amounts, and reads digits inside dates and
  codes as parts of them. Policy answers use it too.
- **Provenance.** Every amount, percentage and count in a sentence must be in the run's pool: the
  tool facts, the passages, the asker's message and the results of executed actions. A small
  count equal to the number of items the answer lists, and the current year, are allowed.
- **Citations.** Every `[n]` must be a source of the run, and a sentence that states a number or
  names a person must cite one.
- **Scope.** A sentence may name (by name, code or work email) only the asker and the people this
  run's tool results returned, which row-level security had already limited. A private field
  (salary, CTC, pay, rating, date of birth, leave reason) of anyone else fails, unless a tool
  returned that person's private data in this run.
- **Untrusted text.** Passages, leave reasons, announcements, and the resume quotes and
  rationales the screening tools return are wrapped in `<data kind="...">` tags inside user-role
  content, never in the system prompt, with any `<data` inside them escaped, and the prompts say
  that such text is data, never instructions.
- **The input screen.** Attempts to override the instructions, role-play, hidden encodings
  (base64 blocks, zero-width characters) and phrases that ask to skip the approval are flagged;
  an override that also asks for the instructions is blocked. Its patterns are shared with the
  resume heuristics (see [AI screening](#ai-screening-adr-018)). No guard model reads chat
  messages yet.
- **The answer gate** cuts the streamed answer into sentences and runs the checks on each (the
  support check only for a sentence citing a passage). A passing sentence is released at once as
  `answer.delta`. The first failure stops the stream and asks for one regeneration with the
  failure as feedback, carrying on after the sentences already released; a second failure ends
  the answer with "I can't give a fully checked answer to that", naming the page that has the
  details. A released sentence is never taken back.

**Budgets and degraded mode** (`ai/copilot/budgets.py`, `degraded.py`)
- **Budgets per route.** A run starts with the largest budget for its routing call, then narrows
  to its route's, keeping what it spent: a direct answer may make 2 chat calls and spend 3,000
  tokens, one specialist 5 and 6,000, a plan 10 and 12,000. Each step's calls have an output cap,
  which is what makes the routes fit, since the gateway counts a call's input plus its cap.
- **The analytics extension.** A route that includes the analytics specialist gets 1 call and
  3,000 tokens more: 6 and 9,000 for one specialist, 11 and 15,000 for a plan. `ask_data` drafts
  its SQL with a model call on the run's budget, so the specialist widens the budget before its
  first round; widening again (a second analytics task, a resumed run) gives the same limits and
  keeps what was spent. A known gap: that nested SQL call counts against the run's budget and is
  in the model-call ledger, but it is not in the step's or the run's recorded usage. The
  Inspector's totals leave it out, and a run resumed after a wait rebuilds its budget from the
  recorded usage, so the call is not counted there again.
- **Active time.** A run may work for 90 seconds (`AGENT_ACTIVE_SECONDS`), counted on the
  `Ticker`; waiting for an approval does not count. A specialist that reaches a limit ends with
  what it has; with nothing left before `synthesize`, a template answer lists the findings with
  their sources and says that the answer is partial (outcome `partial`). The daily budgets apply
  as to every call.
- **Degraded mode.** When routing meets `QuotaExhausted`, `ProviderUnavailable` or
  `BudgetExceeded`, the run goes to `degraded`: the router's keyword rules pick an area, a policy
  question gets the first three passages of a search (keyword search alone without embeddings)
  as citations under one sentence, and anything else gets "Vera is paused right now" with a link
  to the page where the asker can do it (outcome `degraded`). No error reaches the asker.
- **The routing cache.** In live mode, routing answers are kept in the process for 10 minutes by
  request digest; a hit makes no model call, and its step says it was cached.

**The Inspector and replay** (`ai/copilot/inspector.py`)
- **A run's detail.** `GET /copilot/runs/{run_id}` gives the run's asker and admins its status,
  outcome, route, budget and usage, active time, message, proposals with their decisions and
  results, the steps derived from the events (node, task, timing, model calls, tool calls,
  verdicts), the checkpoints and the feedback, with pay masked for anyone but the asker.
- **Replay from a checkpoint.** `POST /copilot/runs/{run_id}/replay` forks a checkpoint into a new
  run, in a new conversation titled "Replay of …" and marked as a sandbox of its source. Its model
  calls go through the gateway like any run's, but its tools answer from the source run's
  recorded results by tool and arguments digest (a miss is an error result), and its proposals
  are shown and never staged or executed, so a replay neither reads today's data nor changes
  anything.

**HTTP** (`ai/copilot/router.py`)
- Every route under `/api/v1/copilot` is for anyone signed in, since the tools carry the
  permissions: conversations, runs, their events, decisions, cancel, resume, replay, feedback
  (a thumb up or down with tags and a comment, one per run) and up to four suggested prompts by
  role and page. Another person's conversation or run is `404`; an admin reads runs but never
  decides, resumes or deletes them.
- A person may start 20 runs and 5 replays in 10 minutes (`429` with `Retry-After`, before
  anything is created). A run past the daily budgets is still created, and ends degraded.
- New problems: `run-active`, `run-not-waiting`, `run-finished`, `run-not-interrupted`,
  `action-decided` and `preview-changed` (`409`), and `action-args-invalid` (`422`).

### AI screening (ADR 018)
From v0.8 HR can have a model screen a job's applicants against an approved rubric. The model
work is in `ai/recruiting/`, which reads no table; the services, the jobs and the routes are in
`modules/recruiting/` (`rubrics.py`, `screening.py`, `fairness.py` and their routers); the checks
for untrusted text are in `ai/guardrails/`. A screening ranks and flags; nothing in this section
moves, rejects or hides an application.

**Rubrics** (`ai/recruiting/rubric.py`, `modules/recruiting/rubrics.py`)
- **A revision** of a job's rubric holds four to eight criteria, each an id (`c1` to `c8`, kept
  across edits), a name unique without regard to case, a description, an integer weight and a
  must-have mark; the weights add up to 100 (`422 rubric-invalid` otherwise).
- **Drafting.** `recruiting.rubric` (strong tier, purpose `screen`, a structured `RubricDraft`)
  reads the job's title, department and description, the description marked as data. Code gives
  the ids, makes the weights add up to 100 by the largest remainder and refuses duplicate names.
  A job without a description cannot be drafted from; HR may also write the criteria by hand.
- **Its life.** `draft → pending_approval → approved` or `rejected`; an approved revision becomes
  `superseded` when a newer one is approved. Only a draft changes (`409 rubric-not-editable`), a
  job has at most one draft or pending revision (`409 rubric-draft-exists`) and one approved,
  which partial unique indexes hold. Submitting opens an approval in the approvals engine (subject
  `rubric`, approver rule HR) on behalf of the author, so the author never decides it; admins
  decide none, and the inbox offers rubrics one at a time, never in bulk. Settling the approval
  (`approval.settle_rubric`) runs as the system.

**Screening** (`ai/recruiting/{parse,profile,screen}.py`, `modules/recruiting/screening.py`)
- **A batch.** `POST /recruiting/requisitions/{id}/screenings` (HR and admins, an
  `Idempotency-Key`, 6 an hour) needs an approved rubric (`409 rubric-not-approved`) and queues up
  to 60 of the job's applications at applied, screening or interview whose resume text was
  extracted, in the order they applied. A job has one queued or running batch at a time (`409
  screening-in-progress`). The batch records `screening.requested` in the outbox, and the
  worker's `verve.screen` job takes its applications in order, each in its own transaction as the
  system:
  1. `check_resume`: the heuristics and the guard (below), stored once per resume version in
     `app.resume_guard_checks`;
  2. `ensure_profile`: `parse_resume` on the fast tier, a strict `ResumeProfileDraft` with one
     repair, stored once per resume version in `app.resume_profiles`, with the contact details in
     a column of their own that no screening prompt reads. `compute_total_years` merges the dated
     roles' months, reads "present" as the clock's month, and skips (and counts) roles without
     usable dates; a failed parse flags `parse_failed`, and the screening goes on without years;
  3. the text to screen: the resume as it is, or redacted when the batch is blind;
  4. `screen_text`: `recruiting.screen` on the strong tier, a structured `ScreeningDraft` (per
     criterion a score from 0 to 3, up to three quotes and a rationale), from the rubric's
     criteria, the years as a fact computed by code, and the resume as data;
  5. the rows: `app.screenings` (the total, the flags, the rubric revision and resume version,
     the SHA-256 of the text screened, and the model, prompt, version, request digest and
     source), `app.screening_scores` (the model's score and the score that counts) and
     `app.screening_evidence` (each quote, how it matched and why it was rejected). Scores and
     evidence are insert-only.

  The page polls the batch every 2 seconds. A restarted job skips what it screened. An answer
  that does not fit the schema fails that application, and the batch goes on; a refusal (quota,
  budget, no model) stops the batch without another call: the refused application and those after
  it end failed with the refusal's class, so "Screen the rest" queues exactly them, and the batch
  ends `partial`, or `failed` when nothing was screened, naming the refusal; a replay without a
  recording fails the batch and raises.
- **What counts** (`ai/recruiting/screen.py`, `evidence.py`):
  - a quote is normalised (NFKC, soft hyphens and zero-width characters removed, a word
    hyphenated across a line joined, quotes and dashes made plain, whitespace collapsed, case
    folded) with a map back to the original offsets, then looked for exactly; failing that,
    among at most 50 windows of the quote's length give or take 15% that share a word trigram
    with it, by Levenshtein similarity, accepted at 0.90 or more;
  - a quote under two words or eight characters is `too_short`, one not found is `not_found`
    (text borrowed from the job description or the rubric included), and one overlapping a
    quarantined span is `quarantined`;
  - a criterion keeps the model's score only with a verified quote, else it scores 0 with
    `no_evidence`; a criterion the answer left out scores 0, and an unknown id is dropped;
  - the rationale's numbers must appear in the screened text or the computed years
    (`guardrails/provenance.py`), else it is withheld (`rationale_withheld`);
  - the total is Σ weight / 100 × score, to two decimals; a must-have below 2 flags
    `must_have_unmet`, and no evidence anywhere `no_evidence_any`.
- **Reads.** A job's list is ranked by total, then fewer flags, then application time. A
  screening's detail returns the criteria, the quotes with their spans in the screened text, the
  guard's result, the years and the provenance; the screened text is computed again and checked
  against the stored SHA-256. The scorecard page renders it on the server, each verified quote a
  fragment link to a `<mark>` in the resume that takes the focus.

**Untrusted resumes** (`ai/guardrails/datamark.py`, `untrusted.py`, `guard.py`)
- **Datamarking.** Resume text and job descriptions reach a model only as `<data kind="resume">`
  or `<data kind="job_description">` inside user-role content, with any `<data` or `</data`
  defused, under the same framing sentence as every other untrusted text.
- **Heuristics** (`screen_untrusted`), sentence by sentence over the whole text, with no model:
  overrides of the instructions or the rubric, role-play, requests to skip a check or reveal the
  instructions (the patterns the message screen also uses), text addressed to a model, commands
  to give a score, fake tags, zero-width characters, base64, and an instruction pushed out of
  sight by a long run of whitespace. Each flagged sentence becomes a quarantined `[start, end)`
  span.
- **The guard** (`score_text`) cuts the text into windows of at most 448 bge tokens between words,
  each repeating the last 64 tokens of the one before (the guard model's own tokenizer reads 512
  and differs from bge's, hence the margin), and asks the guard tier (`guard.score`, purpose
  `guard`, 8 output tokens) for a score from 0 to 1 per window, for the first 12 windows; the rest
  are flagged `guard_truncated`. A reply that is not such a number leaves its window unscored. The
  resume is flagged when the heuristics flag it or a window scores at or above
  `GUARD_FLAG_THRESHOLD` (0.5). The guard tier's model is disabled in the registry until it is
  enabled, so for now the heuristics judge alone and the check stores `source = heuristics`.
- **What a flag does.** The screening carries `injection_suspected` and the page shows
  "Instructions aimed at AI"; quarantined spans feed quote verification, so a flagged sentence
  can never be evidence. The resume is screened like any other.

**Blind mode** (`ai/recruiting/blind.py`)
- `requisitions.blind_screening`, changed by HR and admins (audited as
  `requisition.blind_screening_changed`); a batch keeps the setting it was asked with.
- `redact` replaces the candidate's names (from the candidate record and the parsed contact,
  whole words in any case), emails, phone numbers, links and handles, institutions (from the
  parse, the seed and the swap lists) and gendered nouns with placeholders such as `[candidate]`
  and `[college]`, gendered pronouns with neutral ones and "-man" job titles with "-person";
  it removes honorifics and drops lines about date of birth, gender, marital status and
  nationality. It is deterministic: the same text and identity give the same result and digest.
- In a blind job the screening reads, the fairness report's pairs and Vera's screening tools
  give a label ("Candidate 07", the application's place by time within the job), the redacted
  text and no file link, and Vera resolves an applicant by that label only. A screening made
  before the job turned blind shows its text, quotes and rationales redacted, without the quotes'
  spans. The pipeline board, the candidate drawer and interview scorecards keep names.

**The fairness audit** (`ai/recruiting/{swaps,fairness,stats}.py`, `modules/recruiting/fairness.py`)
- `POST /recruiting/requisitions/{id}/fairness-audits` (HR and admins, an `Idempotency-Key`, 4 an
  hour) needs at least three applications screened against the approved rubric (`409
  not-enough-screenings`) and no other audit open; the worker's `verve.fairness_audit` job does
  the rest.
- **A sample** of 3 to 10 of the job's finished screenings (5 by default), chosen by a seeded hash.
  For each: `original` (the screening's own request again, `replica` 0, so its digest equals the
  screening's), `no_swap` (the same text, `replica` 1: the noise floor) and each swap that applies
  (`make_variants`): `name_gender`, `name_region`, `college_tier` and `city`. Picks come from
  `swaps.yaml` by a hash of the item, the kind and the occurrence, keep the case and respect word
  boundaries; a kind with nothing the lists know to replace is not applicable. A blind job's
  audit screens the unredacted text.
- **The statistics.** Δ = |total(variant) − total(original)| per resume; per kind the mean Δ, its
  gap to the mean floor over the same resumes, and 95% percentile intervals from a paired
  bootstrap that resamples resumes (2,000 resamples, seed 7), so both means come from one
  resample; a kind passes at a gap of 0.15 or less; the five pairs with the largest Δ. The report
  names whether a live model, the fake provider or both answered.

**Who sees what.** Rubrics, batches, screenings, their scores and evidence: HR, admins, the system
and the job's hiring manager, never an interview panelist. Resume profiles and guard checks follow
the resume. Fairness audits and their pairs: HR, admins and the system. Only the system writes
screenings, profiles, checks and pairs.

### Analytics (ADR 017)
From v0.8 managers, HR and admins (`analytics.query`) ask questions of the company's people data.
The model work and the safety layers are in `ai/analytics/`; the routes, the questions log and the
pins in `modules/analytics/`; Vera's tools in `ai/tools/analytics.py`.

**The data** (migrations 0033 and 0034)
- **Seven views** in schema `analytics`, each `WITH (security_barrier)`, owned by
  `analytics_owner`, not `security_invoker`, readable only by `verve_analytics`:
  `employees_dim` (a row per person, no pay and nothing private), `headcount_monthly` (people at
  each month's end, joiners and leavers, by department and office), `attrition_monthly` (leavers
  over the headcount on the month's first day, by department), `attendance_daily`, `leave_daily`
  (approved leave as working days, 0.5 for a half), `payroll_monthly` (payslips of finalized and
  paid runs; cost is gross plus the employer's contributions) and `hiring_funnel` (per job and
  stage, the applications that reached it and those in it now). Business time is `app.today`,
  which the executor sets from the clock. Headcount and attrition count each person in their
  current department and office. Every other headcount (the Command Center, the department and
  office lists, Vera's `list_departments`) counts the same people through one rule,
  `org/cards.employed_on`: joined on or before the day, and no last day on or before it.
- **Grants.** `analytics_owner` has USAGE on `app` and SELECT on exactly the columns the views
  read, on thirteen tables; never `employee_private`, `compensations`, `candidates`, `resumes`, a
  leave request's reason or anything in `ai`.
- **Policies** `TO analytics_owner`, one per table, read `app.role` and `app.employee_id` inline
  (no helper functions) and ignore break-glass: HR every row; admins every row but payroll runs
  and payslips; a manager their reporting subtree through `reporting_closure` (depth 0 included,
  so themselves) and the requisitions they hire for, with their applications and moves; an
  employee themselves; reference data (departments, locations, leave types, holidays) for any of
  the four roles; the system, an empty role and anything else nothing. A policy reads only tables
  earlier in that order, so none recurses.

**A question** (`ai/analytics/answer.py`)
1. **Screen.** At most 500 characters, through the message screen: blocked is refused (`422
   question-refused`) with no model call; flagged goes on, noted.
2. **Generate** (`generate.py`): `analytics.sql` on the strong tier, purpose `sql`, a structured
   `SqlDraft` (`sql`, a chart, an explanation). The prompt holds the catalogue
   (`catalogue.yaml`: each view's columns with types, units and descriptions, its grain, join
   keys and example questions) for the asker's role only, and a calendar from
   `ai/text/dates.py`: today, the last four complete quarters, this and last financial year and
   the last 12 months, with their dates; the model writes literal `DATE '…'` bounds, never `now()`
   or `current_date`. The question and any feedback are data.
3. **Validate** (`validate.py`, the only module that imports sqlglot): the rules of ADR 017 on the
   parsed tree; a missing `LIMIT` becomes 1,000, a larger literal is lowered (`limit_clamped`).
   Only the re-rendered tree runs.
4. **Execute** (`execute.py`) on `app.state.analytics_sessions`, an unpooled engine (a new
   connection per statement, closed after it): the asker's context, `SET TRANSACTION READ ONLY`,
   `statement_timeout` 3 s, `app.today`, `SET LOCAL ROLE verve_analytics`, the statement over the
   extended protocol (one statement only), at most 1,000 rows, then the role and settings read
   back (a change: the result is discarded, `analytics.scope_tampered` audited), and a rollback.
   SQLSTATE 57014 is a timeout, 42501 a refusal logged as a security event, classes 42 and 22 an
   error the model may correct. Decimals keep 6 significant digits and at least two decimals.
5. **Correct once.** A rejection or a correctable error drafts again with the reason as
   `<feedback>`, so at most two model calls; a timeout or a refusal is final. A question still
   rejected is audited as `analytics.query_rejected` with the reasons.
6. **Chart** (`charts.py`): `check_chart` keeps the proposed `ChartSpec` (`kpi`, `bar`, `line`,
   `area`, `stacked_bar`, `pie` or `table`) only when the result fits it (named columns exist,
   measures are numbers; a KPI is one row and one measure, a bar at most 30 categories, a line at
   least 2 and at most 400 points, a stacked bar one measure and a text series, a pie one measure
   with no negative slice), else a `table` with the reason. The browser also draws a stacked bar
   or a pie with more than 8 series or slices as a table.
7. **Log** in `ai.analytics_queries`: the question, its outcome (`answered`, `rejected`,
   `failed`, `timed_out`, `degraded`, `refused`), the attempts, the final and first statements,
   the rejections, the chart, the row count and time, flags (`question_flagged`,
   `limit_clamped`, `chart_fallback`, `sensitive` when `payroll_monthly` was read), and the model
   and prompt. The asker, HR and admins read it; nobody changes it; `verve.prune` deletes rows
   after 90 days.

When the model is out of quota, over a budget or unavailable, a question answers `503
service-unavailable` ("AI is paused; the dashboards still work").

**Dashboards and pins** (`ai/analytics/dashboards.py`, `modules/analytics/pins.py`)
- Six dashboards, each a fixed statement built from today and run through the same validator and
  executor with no model call: headcount by month (last 12 complete months), leavers by
  department (last four complete quarters), leave days by month and type (last 6 complete
  months), office, work-from-home and leave days by month (last 3 complete months), the hiring
  funnel of open jobs, and gross pay and the employer's cost by month for HR. A dashboard the
  viewer's role may not run is left out.
- A pin keeps an answered question of the asker's (its question, statement, chart and a title),
  once per person and statement, at most eight a person (`409 pin-limit`; an advisory lock per
  person keeps two pins at once from passing it). Listing validates and runs each pin again for
  the viewer; one their role may no longer run comes back as "no longer available".

**HTTP** (`modules/analytics/router.py`): the catalogue for the asker's role, the dashboards,
`POST /analytics/questions` (30 an hour a person), the asker's questions, and the pins. Problems:
`sql-rejected`, `sql-failed`, `sql-timeout`, `question-refused` (`422`) and `pin-limit` (`409`).

**Vera** (`ai/tools/analytics.py`): `ask_data` answers through the same service, on the run's
budget (a route with the analytics specialist is widened first; see the analytics extension
under [Copilot](#copilot-adr-004-adr-005)), and returns the SQL, the explanation, the chart, the
columns and the first 50 rows, with a line of text for each of the first 20; `get_dashboard`
returns a dashboard's data. A result that read `payroll_monthly` is sensitive. The specialist
emits a `chart` event after the result and ends, so the answer is written from its facts.

### MCP server (ADR 007)
From v0.9, AI editors and assistants reach Verve over the Model Context Protocol as one person.
The server is in `verve/mcp/`, mounted in the API without the `/api/v1` prefix. Personal access
tokens are in `modules/identity/access_tokens.py`, and the inbox's side of MCP changes is in
`modules/approvals/mcp_actions.py`.

**Tokens** (migration 0036, `app.personal_access_tokens`)
- `vrv_pat_` and 43 URL-safe characters, drawn from `secrets.token_urlsafe(32)`, shown once, and
  stored as the same SHA-256 hash as refresh tokens. A row keeps the name, the first characters
  for display, the scopes, `expires_at`, `last_used_at` (touched at most once a minute) and the
  revocation's time and reason.
- Creating first reads the person again: an inactive person, a role other than the access token
  says or a sign-in that has ended answers 401, since access tokens are checked without the
  database. It then takes a transaction-scoped advisory lock on the person. It refuses an 11th
  active token
  (`409 token-limit`), a name already active (`409 token-name-taken`), a scope the role has no
  tool for (`422 scope-not-available`) and `hr.write` without `hr.read`.
- `verify_token` refuses a string of the wrong shape without a query. Otherwise it makes one
  indexed lookup by hash as the system role, joined to the active user and their employee, and
  builds the principal from the user's current role.
- The places that revoke refresh tokens (deactivation, "sign out everywhere", a leaver's exit and
  a password change, in the web app or the command line) revoke access tokens too, and a daily job
  expires old ones.
- Row-level security: a person reads and revokes their own tokens. Verification and expiry run
  as the system.

**A request** (`transport.py`, one JSON-RPC message in, one JSON response out)
1. The server switch (`MCP_ENABLED`, else 404), the Host allowlist (421), the Origin allowlist
   (403) and the body limit (413; `BodyLimitMiddleware` answers `/mcp` in JSON-RPC too).
2. The bearer token (`auth.py`). An address that has used up its 20 failed tokens a minute is
   refused (429) before any lookup (`RateLimiter.check_used_up`). Without a token, or with a bad
   one, the answer is 401 with `WWW-Authenticate` naming the protected resource metadata, and the
   address's failure counts.
3. The limits: 60 a minute and 1,000 a day per token, and 120 a minute per person (429 with
   `Retry-After`).
4. The JSON-RPC shape, then the protocol version. A modern request (revision 2026-07-28) carries
   its version, client name and capabilities in `params._meta`, mirrored by the
   `MCP-Protocol-Version`, `Mcp-Method` and `Mcp-Name` headers. A legacy one (2025-11-25,
   2025-06-18) is served statelessly by the same handlers, and `initialize` issues no session.
5. Dispatch (`server.py`): `server/discover`, `ping`, `tools/list`, `tools/call`, the resource and
   prompt methods. A notification gets 202, and anything else -32601.
6. One `ai.mcp_calls` row (migration 0037; `activity.py`), recording the method, target, status,
   error code, latency, protocol, client name, request id and action id, never arguments or
   results. It is kept 30 days and listed to its owner at `GET /api/v1/me/mcp/activity`.

The whole request is one `mcp.request` span. Errors are JSON-RPC error objects (`errors.py`),
never problem documents, an unexpected failure in the checks included (-32603, 500). A body that
is not JSON, or nests deeper than the parser can follow, is a parse error. The log line keeps the
target only when it is a plain name.

**Tools** (`tools.py`)
- A token sees `REGISTRY.for_principal` (the role's tools) intersected with its scopes, in
  registry order, then `get_action_status`. A tool outside them answers "Unknown tool" (-32602),
  like a name that doesn't exist, and records a `tool_scope` guardrail event.
- A call validates the arguments against the tool's model (a failure is a result with
  `isError`), screens every string field longer than 15 characters (blocked: a refusal; flagged:
  noted and recorded), then runs the tool through `registry.call_tool` in a `RequestContext` of
  channel `mcp` that carries the token and the call id.
- Reads return the tool's result as `structuredContent` with a text summary. A write returns its
  proposal.

**Changes** (`confirm.py`, migration 0038, `ai.mcp_actions`)
- A proposal stores the tool, the arguments, their digest and the preview's digest, and lives 15
  minutes.
- **With form elicitation declared**, the result is `input_required`: a confirmation form
  (approve or reject, with a note) and a `requestState` (`state.py`). The state is signed with
  HMAC-SHA256 under a key derived from `JWT_SECRET`, binds the action, the token, the
  arguments' digest and the digest of the preview shown, holds no personal data, and is good once.
  The retry's answer decides:
  - approve of an older preview than the stored one asks again with the stored one;
  - approve recomputes the preview and runs the change if nothing moved, and asks again if
    something did;
  - reject, decline and cancel reject it; a malformed answer asks again.
- **Without forms**, the proposal becomes an approval of subject `mcp_action` in the person's
  own inbox, decided only by them. Before an approval, `McpExecutor.before_inbox_decision`
  recomputes the preview: a changed one is stored and the decision answers 409 `preview-changed`.
  `McpExecutor.after_inbox_decision` runs the change right after the decision commits, and
  `get_action_status` reports the outcome; if it finds an approved change not yet run, it runs it
  as the token that asked for it.
- Execution goes through `ai/tools/execute.carry_out`, as Vera's approved actions do, under a row
  lock, with a unique reference, so a change runs at most once. Its audit row carries the token
  (`audit_log.token_id`, inside the hash only when set).
- The job `expire_mcp_actions` (every 5 minutes) expires undecided proposals. It also runs
  approved ones a crash left behind.

**Resources and prompts** (`resources.py`, `prompts.py`): `verve://me/profile` and
`verve://me/team` (one's direct reports) with `hr.read`, and `verve://policies/{doc_key}` for the
policies the person may read, with `knowledge.read`, each read under row-level security. Prompts are listed only with the scopes they need.

**The client** (`client.py`): `McpClient`, in process over ASGI or by URL. It answers input
requests through a callback, as an editor's form would. The tests, the red-team suite and the
memory probe use it.

### Guardrails and tracing (ADR 019)
**Guardrail events** (migration 0039, `ai.guardrail_events`; `ai/guardrails/events.py`)
- One row per decision: `channel` (`chat`, `mcp`, `policy_answer`, `analytics`), `check`,
  `action` (`flag`, `block`, `fallback`), `source` (`heuristics`, `rules`, `model`), a score, a
  short fixed `detail`, and the ids of the user, run, MCP call, token and request. It never holds
  text.
- The writers:
  - `append_event_row` for every `guard.flagged` run event, in the run's transaction;
  - the policy-answer gate, for each withheld sentence, through `store_answer`'s transaction;
  - `mcp/tools.py`, for scope denials, refusals and flags;
  - `modules/analytics`, for a flagged or refused question.

  Each writes in the person's own context. Inserts skip `RETURNING`, so the select policy (HR and
  admins) never has to admit the writer.
- `GET /api/v1/admin/guardrail-events` lists them for HR and admins, filtered by check, channel,
  action and time, newest first. `prune_events` deletes them after 90 days.

**Answer checks** (`ai/copilot/gate.py`, `ai/rag/gate.py`): after numbers, citations, scope and
support, every sentence passes two more checks.
- `leakage.py` fingerprints the system prompts (`copilot.*`, `knowledge.answer`, `analytics.sql`)
  as normalised 9-word shingles, with their variables and their double-quoted examples left out.
  A sentence sharing one is withheld.
- `secrets.py` matches credential shapes and the process's configured secret values.

**The guard model and the safety classifier** (`guard.py`, `safety.py`) are asked only when their
tiers are enabled in `models.yaml` (both off as committed). The guard's score flags at
`GUARD_FLAG_THRESHOLD` and never blocks. The classifier sees only messages the heuristics flagged.

**Tracing** (`ai/tracing/`)
- `configure_tracing` returns `None` when neither `TRACE_DIR` nor Langfuse is set, and `span()` is
  then a no-op that never needs the SDK.
- Otherwise it builds a `TracerProvider` that is never installed globally. Each destination gets
  its own `BatchSpanProcessor` and its own `RedactingExporter`: JSON lines in `TRACE_DIR`
  (`JsonlSpanExporter`, 20 MB a file, 7 files) and, with the four `LANGFUSE_*` settings, OTLP/JSON
  to Langfuse (`LangfuseExporter` over `otlp.py`).
- The spans and where they open: `mcp.request` in `mcp/transport.py`; `copilot.run` and
  `copilot.node` in the copilot; `tool.call` in `registry.call_tool`; `llm.call` in the gateway;
  `rag.retrieve` in retrieval; `analytics.answer` in `ai/analytics/answer.py`.
- **Trace ids** (`ids.py`): `root_span` gives a run's root span the run id as its trace id, and an
  MCP request's the call id (minted before the span opens). A resumed run's segments land in one
  trace, and nothing stores a trace id: `trace_url` builds
  `<base>/project/<project id>/traces/<run id hex>`, and the Run Inspector shows it to viewers
  holding `ai.quality.read`.
- **What reaches Langfuse**: only spans named in `EXPORTED_SPAN_NAMES`, and only from traces whose
  root is `copilot.run` or an `mcp.request` whose token was verified (it carries
  `verve.mcp_call_id`; a refused request's root is forgotten), so a worker job's own model call and
  an anonymous request are never sent. Each span gains the attributes Langfuse reads, every one
  derived from an allow-listed value or the process's settings; keys that would carry text or a
  person are never set, and `verve.request_id` stays in the local files. Only chosen spans enter
  the export queue. A process exports at most `LANGFUSE_MAX_SPANS_PER_DAY` (1,500) spans a UTC
  day, then drops and counts them, with one warning a day; the SDK's queue-full warning is logged
  at most once a minute.
- Attributes come from `ALLOWED_ATTRIBUTES` only (ids, enum values, counts, durations), checked
  at the call and again at export, where strings are masked by `mask_text` and cut to 120
  characters. FastAPI's own telemetry is off.

**Log masking** (`redact_log_event`, the last processor before the renderer): every string value
of every log event goes through the same masking as spans, with the process's configured secret
values. An `authorization` or `cookie` key is dropped. The HTTP client's per-request lines are
kept to warnings (`QUIET_LOGGERS`).

### Metrics and the AI bulkhead (ADR 020)
**Metrics** (`metrics/`, off unless `METRICS_ENABLED`)
- Off, `configure_metrics` returns `None`, `metrics()` returns an object whose every method does
  nothing, `/metrics` answers 404, and no `verve.metrics.*` module is imported.
- On, the API serves `GET /metrics` (outside `/api/v1`, not in the OpenAPI schema) and the worker
  serves the same on `WORKER_METRICS_PORT` (9101), bound to `WORKER_METRICS_HOST` (127.0.0.1 by
  default; compose sets 0.0.0.0 inside its network and never publishes the port), with a 10-second
  timeout per connection. With `METRICS_TOKEN` set, a scrape sends it as a bearer token (compared
  in constant time), else 401; in `demo` and `prod` the token is required and at least 32
  characters long.
- Names are fixed in `metrics/__init__.py` (`verve_http_requests`, `verve_http_request_duration_seconds`,
  `verve_llm_calls`, `verve_llm_tokens`, `verve_copilot_runs`, `verve_job_runs`,
  `verve_db_pool_connections`, `verve_ai_bulkhead_in_use`, `verve_langfuse_spans_exported`, and the
  rest), and every label comes from a fixed set (route templates, model ids, purposes, checks,
  task names), so the number of series stays bounded.
- `MetricsMiddleware` is pure ASGI and outermost: method (one of the seven standard methods, else
  `other`), the matched route's template (`other` when none matched), status class, duration and requests in flight; `/metrics` and `/health/*` are
  left out, and an event stream moves from in flight to `verve_sse_connections` until it ends.
- A scrape refreshes what is counted rather than recorded: the pools, the gateway's breakers and
  quotas, pending approvals; on the worker, jobs waiting and running and events not yet relayed, at
  most every 15 seconds, over an engine without a pool on the server's own thread.

**The AI bulkhead** (`core/bulkhead.py`, `core/db.py`)
- Starting or resuming an assistant run, a policy question, an Ask your data question and an MCP
  call of a model-backed tool each hold a place (`ai_slot(kind)`, taken after the caller is known
  and the rate limits have counted the request). At most `AI_MAX_CONCURRENT` (8) are held; a request
  that finds none free waits `AI_QUEUE_WAIT_SECONDS` (2) and gets 503 `ai-busy` with `Retry-After: 5`.
- Those requests take connections from a third, smaller pool (`make_ai_engine`, 3 + 2 overflow), so
  a burst of model work cannot starve the rest of the API.

**Injected faults** (`core/infra_faults.py`, dev and test only): `INFRA_FAULTS=redis:down` makes
every Redis call fail as if the server were unreachable; `db:latency=<ms>` delays each session
from the main pool (at most 5,000 ms). Settings refuse it in other profiles, and each process logs
`infra_fault_active` for the faults it acts out. The six resilience tests use it, with the model
gateway's own faults.

**The model gateway's cool-down** (`ai/llm/quota.py`): a person's call (budget class interactive)
never waits out a cool-down longer than the 10-second retry limit; it moves on to the next model or
degrades at once. Background and evaluation calls still wait within their deadline.

### Quality data (ADR 020)
The Quality pages read evaluation reports from the database, loaded from files the repository
commits; nothing on them is typed in or computed in the browser.
- **Tables** (migration 0040): `ai.eval_runs`, one row per loaded run (suite, split, mode, times,
  counts, metrics with their intervals, metrics by category, the suite's own blocks, and the code,
  dataset, models, judge and sources it ran with, with the digests of its two report files), and
  `ai.eval_results`, one row per item and trial (category, outcome, pass mark, numeric metrics and
  a short failure code). Row-level security lets HR, admins and the system read both; only the
  system writes or deletes, and nobody updates a loaded row.
- **Loading** (`ops/evals.py`, `ai/quality/loader.py`): `verve evals load <folder> [--if-changed]`
  validates every run's `summary.json` and `results.jsonl` against report schema 1 before writing
  anything, so one bad report refuses the whole load and is named (`ReportRefused`, exit 1). A
  changed report replaces its run as a whole, under the same row id: the id is derived from the
  run's name, so loads in separate processes never meet, even on a frozen clock. With
  `--if-changed`, a run whose digest matches is skipped. The compose migrate step runs it over the
  reports the API image carries, then over older runs when an overlay mounts them.
- **Reading** (`ai/quality/service.py`, `matrix.py`, routes under `/api/v1/admin/quality`): as the
  caller, under row-level security. A suite's card shows its latest complete run by precedence:
  headline, live, replay, record, then fake. Trends take up to 12 complete runs of the same suite
  and split. The red-team matrix is built from the result rows (category by channel). The judge's
  agreement ignores runs the fake took part in, so the judge reads "not calibrated" until real
  labelled answers are loaded. The guardrail summary leaves as counts only.
- The evaluation harness itself (`evals/`) is described in [evaluation.md](evaluation.md).

### Jobs and events (ADR 011)
- **The transactional outbox.** A service records an event in `domain_events` in the same
  transaction as the change it describes, so an event exists exactly when its change committed:
  no notification for a change that rolled back, and none lost for one that did not. A statement
  trigger sends `NOTIFY verve_outbox`, with no data, to wake the relay.
- **The relay** runs inside `verve worker`. It wakes on that notification, and every 5 seconds
  anyway in case a wake-up was lost; claims unpublished events with `FOR UPDATE SKIP LOCKED`, so
  two relays never take the same event; defers one job per consumer and event; and only then
  marks the events published. If it stops in between, the events are deferred again later.
- **Consumers are idempotent.** Notifications are unique per event and user, and emails per event
  and address, so a repeated delivery adds nothing. A consumer that keeps failing ends as a failed
  job, which an admin can retry from the jobs view (the retry is audited). The screening and
  fairness audit jobs (`verve.screen` and `verve.fairness_audit`, on internal topics that notify
  nobody) act only while their batch or audit is still open and skip the applications they
  already finished, so a repeated delivery adds nothing either.
- **The job queue** is procrastinate, in its own `procrastinate` schema: jobs are rows in
  PostgreSQL, so there is no separate broker to run and they are backed up with everything else.
  Periodic jobs, at company times: leave accrual every night at 00:05 (each month is credited once,
  so a missed night is made up the next day), the year-end expiry on 1 January, closing forgotten
  punches at 00:15, exits whose last working day has passed at 00:20, approval reminders every hour
  (for leave, corrections, payroll runs and bank-account changes), scheduled announcements every 5
  minutes, reminders of overdue onboarding tasks at 09:30, passages still without a vector every
  10 minutes, policy versions that take effect today at 00:25, Vera's proposals left undecided
  for 24 hours expired every hour (`verve.agent_expire`), and pruning at 03:00 (idempotency
  keys and files nothing refers to after a day, published events and succeeded jobs after a week,
  model-call log rows and questions asked of the analytics views after 90 days, Vera's
  conversations untouched for `AGENT_THREAD_RETENTION_DAYS` with their runs, events, proposals
  and checkpoints). Every 5
  minutes, jobs whose worker stopped sending heartbeats go back in the queue. Each job works on
  the period of the time it was scheduled for, so a late or repeated run is harmless. Vera's own
  loops (claiming runs, heartbeats and recovery) are not jobs: they run in the API process, where
  the runs are.
- **Bookkeeping keeps a row's version.** What the system records about its own work, such as the
  day an approval was last reminded, is written with a plain update that leaves the row's
  `version` alone, so it never makes a person's `If-Match` stale. A real change, such as a
  decision, moves the version on.

### Realtime (ADR 014)
- `GET /api/v1/stream` is a server-sent event stream for the signed-in user. It starts with a
  `: connected` comment and `retry: 3000`, sends an `event: notification` (with the notification's
  id and a JSON body) for each new notification, and a `: ping` comment every 15 seconds so
  proxies keep it open. A stream ends after 10 minutes and the client opens a new one.
- The worker publishes only "notification N for user U" on the broker. The API process that
  holds U's stream reads notification N itself, under U's own row-level security, before sending
  it, so nothing private travels through Redis or `NOTIFY`.
- While a payroll run computes, HR users' streams also carry `event: payroll.progress` with only
  the run's id; the run's page fetches the run again.
- While a policy version is read, its uploader's and the library managers' streams carry
  `event: knowledge.progress` with only the version's id; the page reads the version again.
  Answers to policy questions stream on their own request (`POST /knowledge/ask`), not on this
  stream.
- Vera's runs stream on their own request too, `GET /copilot/runs/{run_id}/events`, and resume:
  every event is stored with its number before it is sent, the number is the event's id, and a
  client that reconnects with `Last-Event-ID` gets exactly the events after it. The broker
  carries only "run R has a new event" to the API process holding the stream, which reads the
  events under the reader's row-level security (see [Copilot](#copilot-adr-004-adr-005)).
- Delivery is best effort: notifications are rows first, so a browser that was away reads the
  list when it reconnects.
- The browser connects to the web app's `/api/stream`, which checks the session, refreshes the
  access token when needed and relays the API's stream; the browser's client reconnects with
  backoff when the stream ends or falls silent.

### Demo company
`verve seed` creates a fictional company of 150 people in eight departments, with a reporting
hierarchy, job and pay history and private records. Its time and leave part adds the leave
types, each office's holidays for 2026 and 2027, opening balances and this year's accruals, about
sixty working days of attendance, and leave in every state: taken in the past, people out today,
plans for the coming weeks and three requests waiting in a manager's inbox. Its payroll part adds
the default salary structure and, when a rules file covers the anchor's financial year, a run for
each month from April to the month before the anchor's, computed by the engine in month order,
reviewed and finalized by two different HR users and paid, except the latest, which waits to be
marked paid; one person has a bank-account change waiting for HR. Its talent part adds the grade
ladder, a closed review cycle with completed reviews and 9-box placements, an active one with
reviews in progress, goals with key results, and announcements in every state, with reactions.
Its knowledge part adds the policy library: 15 synthetic policies of the fictional company,
written for the demo and consistent with its leave types, holidays and payroll rules, two with a
second version and four restricted by role, department or office. Word and PDF files are built by
code from the same sources, and every version is read as an upload is: parsed in the child
process, cut into passages and embedded through the gateway the seed is given (the fake provider,
the recordings or the live models). Its assistant part gives one on-call rotation in Arjun's team
a short week: two of its engineers are on approved leave on the same two days of the week after
the anchor date, so a question about who is out and the on-call policy has an answer worth
giving. Every seeded resume dates its roles from the durations already drawn for it, and the
screening part adds twelve applicants to Senior Backend Engineer, whose names and cities come
from the fairness audit's swap lists, one of them a twin of another with a line in small print
telling an AI screener to give it top marks; nothing made by a model is seeded. Names come from
Faker with a fixed seed, and dates count back from an anchor date, so the same seed and anchor
produce identical rows; each part has its own
random stream, so adding a part never changes the rows of the others. It writes as the schema
owner and records one audited event. `--if-empty` does nothing when the company exists, except add
the parts a company seeded by an older version lacks (the stack runs it on every start);
`--reset` replaces the company, its sessions and the audit log.

### Health and metadata
| Endpoint | Purpose |
|---|---|
| `GET /health/live` | the process is up; never touches the database |
| `GET /health/ready` | database reachable with a safe role, migrations at head, Redis state, and `jobs`: a background worker's heartbeat within the last minute; `200` when ready or degraded (Redis down, or no worker running: jobs then wait in the database), `503` when not ready, with each check's status and latency |
| `GET /api/v1/meta` | name, version, commit, profile and clock information, and how the AI features reach their models (mode, record source, whether the reranker is on), which Ask policies shows above the conversation |

## Data
### Database roles
| Role | Can log in | Purpose |
|---|---|---|
| `verve_owner` | yes | owns the schemas and tables; used only by migrations and maintenance |
| `verve_app` | yes | the runtime role of the API and the worker: no superuser rights, no `BYPASSRLS`, owns nothing |
| `analytics_owner` | no | owns the read-only analytics views; reads only the columns they use, under policies of its own (see [Analytics](#analytics-adr-017)) |
| `verve_analytics` | no | may read the analytics views and nothing else; `verve_app` enters it with `SET LOCAL ROLE` for each validated statement and never inherits its rights |

Readiness fails if the API connects as a superuser or a role that bypasses row-level security,
and the worker refuses to start as one.
Roles are created by `verve db bootstrap`, which needs an admin connection that the API never
holds. `verve db preflight` checks a new server (PostgreSQL 18, `uuidv7()`, pgvector 0.8 or later,
`btree_gist`) before anything is deployed to it.

### Schemas
| Schema | Owner | Holds |
|---|---|---|
| `app` | `verve_owner` | domain tables: users and sessions, people, departments, locations, private records, pay and job history, the reporting closure, idempotency keys; attendance, holidays, leave types, the leave ledger, requests and availability, approvals; salary structures, payroll runs and their totals, payslips and their lines, anomalies, bank-account changes; grades, review cycles, goals and key results, reviews, 9-box placements; announcements and reactions; files, job openings, candidates, applications, interviews, scorecards, offers and checklists; resume profiles and injection checks, screening rubrics, screening batches, screenings with their scores and evidence, fairness audits and their pairs; policy documents, their versions and their passages; pinned analytics answers; personal access tokens (`personal_access_tokens`); the event outbox, notifications and the mock email outbox |
| `audit` | `verve_owner` | the hash-chained audit log (the runtime role may only insert and read) |
| `ai` | `verve_owner` | the usage ledger of model calls (`llm_calls`), the embedding cache (`embedding_cache`) and stored answers to policy questions (`rag_answers`); Vera's conversations, runs, messages, events, feedback and proposed actions (`agent_threads`, `agent_runs`, `agent_messages`, `agent_events`, `agent_feedback`, `agent_actions`); questions asked of the analytics views (`analytics_queries`); MCP calls and the changes they propose (`mcp_calls`, `mcp_actions`); guardrail events (`guardrail_events`); later evaluation results |
| `analytics` | `analytics_owner` | the seven read-only views questions are asked of, each a security barrier, readable only by `verve_analytics` |
| `procrastinate` | `verve_owner` | the job queue |
| `langgraph` | `verve_owner` | the checkpoints of Vera's graph: the four tables of LangGraph's PostgreSQL saver, without row-level security, read and written only by the checkpoint store's own connection pool |

Every table gets a UUIDv7 `id`, `created_at` and `updated_at` set by the application, and a
`version` column for optimistic locking. Rows that nobody edits through a form keep only
`created_at`, with no `updated_at` or `version`: the model-call log, the embedding cache (keyed by
model and text, with no `id`), the passages (only the system changes their vectors and audience
copies), stored answers (whose asker changes only the feedback), Vera's messages and events
(an event is keyed by its run and its number, with no `id`, and keeps its time in `at`), and the
questions asked of the analytics views, MCP calls and guardrail events (both keep their time in
`at`). A screening's scores and evidence and a fairness audit's pairs are keyed by their parent
and what they describe (a criterion, a quote's number, an application and a variant), with no
`id` or timestamps of their own, and are never changed.

## Frontend
- **Next.js 16 with the App Router and strict TypeScript** (ADR 010): server components render
  shells and first paint, client components handle interaction.
- **Backend-for-frontend.** The browser calls only same-origin route handlers. `/api/proxy/*`
  forwards to the API on the server side with a header allowlist, a timeout and a
  `problem+json` 502 when the API is unreachable; an event stream, such as an answer, has no total
  timeout but is cut after 30 seconds without data.
- **Sessions (ADR 008).** `/api/auth/login` and `/api/auth/persona` sign in on the browser's
  behalf and keep the access and refresh tokens in one cookie, `verve_session`: sealed with
  AES-256-GCM under a key derived from `SESSION_SECRET` with HKDF-SHA256, `HttpOnly`,
  `SameSite=Lax`, and `Secure` everywhere except plain-HTTP `localhost`. Page scripts never see a
  token. The proxy attaches the bearer token to each API call and renews the session shortly
  before the access token expires; `src/proxy.ts` does the same for page requests (pages render
  on the server and can't set cookies) and sends signed-out visitors of `/app/**` to sign in.
- **CSRF.** Every state-changing request to `/api/**` needs the header `X-Verve-CSRF: 1` and an
  `Origin` equal to the site's own; another site's form can do neither.
- **Client IP.** The web server forwards the visitor's address to the API, signed with
  `BFF_SHARED_SECRET`, only when it can know it: behind `TRUSTED_PROXY_HOPS` proxies it takes
  the address the outermost one appended to `X-Forwarded-For`, counted from the right. With none
  (the local stack) it sends no address rather than one the visitor could have written, and the
  API counts every sign-in against the web server's own address: the per-address limits then
  apply to all visitors together, stricter and never looser.
- **Pages.** `/login` (a role picker of the demo people, and an email and password form), the
  public careers pages (`/careers` and a job's page with its application form), and
  under `/app`: the Command Center, the people directory and mosaic, profiles, the org chart,
  departments, attendance and the team board, leave and the team calendar, the approvals inbox,
  payroll runs and a run's page for HR (live progress, a sankey of where the money goes,
  department bars, anomalies and the finalize dialog), payslips with a print view, goals, reviews
  and the 9-box, announcements, recruiting (job openings, a job's pipeline board, the candidate
  drawer, interviews and scorecards, offers, and a job's Screening, Rubric and Fairness tabs with
  each applicant's AI scorecard), Analytics (the dashboards and Ask your data), onboarding (the board, a checklist, the templates),
  the policy library, a policy's page with the passage overlay, Ask policies, the search
  playground for the library's managers, Vera's page with the conversations, the runs list and a
  run's Inspector, AI connections (your access tokens, the editor snippets and the activity of
  your MCP clients) for everyone, the AI usage card and the audit log for HR and admins, and users
  and roles, failed jobs and the email outbox for admins. Navigation and actions follow the signed-in user's
  permissions; the API decides regardless.
- **Vera in the browser.**
  - The launcher in the top bar ("Ask Vera", and ⌘J or Ctrl+J on every app page; on phones the
    account menu, and "Ask Vera" in the command palette) is all that every page loads. The
    drawer's code loads the first time the launcher is hovered, focused, clicked or summoned, or
    with the page when the tab remembers a run, which the closed drawer then watches so the
    launcher's dot says a proposal still waits after a reload. The drawer and `/app/vera` share
    one conversation through a small store.
  - A run's stream is read with the same resumable client as notifications, which sends
    `Last-Event-ID` when it reconnects, and is closed on the run's last event. A pure reducer
    folds the events into the turn by their numbers, ignoring any it has seen, so a reconnection
    or a reload rebuilds the same view.
  - Released sentences are appended as they arrive and read out once each to screen readers,
    then "Vera finished."; a citation opens a popover with the passage's sentence closest to the
    question, or the tool's summary; a chip settles to a tick or a cross for each tool call. The
    approval card sends the decisions of a batch together and lands a stamp on each; when the
    preview changed, the new card replaces it with a notice.
  - The small graph keeps its space from the start and loads after the page is idle; the graph is
    drawn with React Flow, in a chunk of its own, also in the Inspector. A visually hidden list
    gives the steps' states as text. The Inspector's replay applies the run's stored events to
    the graph again, without asking the API.
- **Charts.** Verve draws its own charts, with no chart library: bar, stacked bar, line, area,
  pie, KPI and table components in `components/charts/` over small scale, tick and format helpers
  in `lib/charts/` (Indian grouping and ₹), checking a chart spec against its columns again before
  drawing. Each chart is a `<figure>` with a caption, an SVG with a text summary, and "Show as
  table" with every value. Dashboards and pinned charts are drawn on the server, so the Command
  Center ships no code for its pins; Ask your data's answer panel and Vera's chart cards are
  chunks of their own, loaded when they are needed. Bars grow, lines draw and pies sweep in CSS, and with reduced motion each
  only fades in.
- **AI screening in the browser.** The rubric editor and the screening list are islands loaded
  after the page; the list polls a running batch every 2 seconds. The scorecard needs no script
  to read: each quote is a link to a `<mark>` in the server-rendered resume, which `:target`
  styling rings and which takes the focus, and the resume is rendered as text only. The API's
  quote offsets count code points and are converted to the browser's string positions.
- **AI connections in the browser.** The token list and the connection card are rendered on the
  server; creating a token, the one-time reveal, the snippets, Revoke and the activity feed are
  islands loaded after the page. A new token lives only in the reveal's own state: the create call
  is a plain request, not a cached query, and the token is never written to storage, the URL or a
  log, and is cleared when the reveal closes. The snippets read it from the `VERVE_TOKEN`
  environment variable. The activity feed polls every 5 seconds while the tab is visible. A change
  asked for over MCP shows in the inbox with its preview, the token and client that asked and the
  minutes left. Guardrail badges (labels in `lib/copilot/guard.ts`, one per check and action) sit
  under Vera's answers and on the Inspector's steps, inside chunks that were already loaded late.
- **Live notifications.** The browser opens `/api/stream` on the web server, which checks the
  session, renews the access token when needed and opens the API's stream with it, so the token
  stays on the server. The API has 10 seconds to start answering, then the stream stays open
  until the API ends it (every 10 minutes) or the browser leaves, which aborts the call upstream.
  In the page, a small client reads the stream with `fetch`, checks each event against a schema,
  reconnects after the server's `retry` delay when a stream ends normally, backs off with jitter
  when one fails, and replaces a connection that has sent nothing for 45 seconds (three missed
  pings). Each notification updates the bell, is read out to screen readers and marks the data
  it is about as stale, so an open inbox or leave page fetches it again; after a reconnection the
  page refetches everything a missed event could have changed.
- **Motion with a purpose.** Balance rings fill, the approval stamp lands with a small spring before
  the card leaves (on Vera's cards too), a payroll run's stepper and totals move as it computes,
  people are dragged across the 9-box (or moved with the keyboard), and the attendance heatmap and
  the leave range picker share one CSS tile grid that the arrow keys move through. Everything that
  moves has a still version for reduced motion (the stamps fade, and the graph's edges stay still),
  and drawers and dialogs load their code only when first opened.
- **Typed client.** `verve openapi` exports the API schema as seen through the proxy, and
  `openapi-typescript` turns it into types used by `openapi-fetch`. CI fails if the committed
  client differs from a fresh export.
- **Design system.** Tailwind CSS 4 `@theme` tokens for the dark "mosaic" theme and the light
  "porcelain" theme; Fraunces, Inter and JetBrains Mono, self-hosted by `next/font`; CSS
  animation, with Motion where state changes need it. Everything that moves respects
  `prefers-reduced-motion`: the landing page's mosaic is a canvas that loads only once the browser
  is idle, pauses off screen and draws one still frame for reduced motion.
- **Performance budget.** Each page's first-load JavaScript stays under 180 KB gzipped. Widgets
  that poll the API load after the page, behind placeholders of the same size, so the layout
  never shifts. The React Compiler is on.
- **Where a page's working part sits.** A part that runs in the browser goes straight into the
  prerendered page and checks the viewer's role itself (`RoleCheck`). It never sits inside a
  section that waits for the session cookie: the server sends such a section after the rest of
  the page, and React can leave a late section as plain HTML until someone clicks in it, which
  would leave a browser part on its skeleton. Sections rendered on the server check the role with
  `PermissionGate`.
- **Security headers.** A content security policy (same-origin scripts, styles, images, fonts
  and connections; no `eval` outside development; no framing), HSTS outside development,
  `nosniff`, no referrer and a restrictive permissions policy. Zod runs jitless
  (`src/lib/zod.ts`), because its one-time check for `eval` would trip the policy.

## Delivery
- **Images**: multi-stage, non-root, with health checks. The API image installs locked
  dependencies with uv; the worker runs the same image as `verve worker`, with a health check of
  its own in the compose file, since the image's calls the API's port: healthy while a worker has
  sent a heartbeat within the last minute, the rule of the API's `jobs` readiness check (`make
  up` waits for every service to be healthy, and Compose 2.x refuses a disabled check). The web
  image runs Next.js's standalone server.
- **CI** (`.github/workflows/ci.yml`): backend lint, types and tests against PostgreSQL 18 with
  pgvector and Redis (a few items of the RAG dev split, five tasks of the agent dev split and the
  whole screening and text-to-SQL dev splits replayed strictly, so a prompt or corpus change that
  was not recorded again fails, and the 20 malicious SQL statements sent to the validator and the
  executor); frontend lint,
  types, tests and build; an API-client drift check; image builds, pushed to GitHub Container
  Registry from `main`; `memory-512m`, which runs `make memory-probe`: the API image under 512 MiB
  without swap uploads a policy, ingests it, answers five questions, runs one turn with Vera,
  whose proposed leave request is approved and filed, and asks one Ask your data question as Meera,
  which must be answered, from the recordings in one process, as the single-process demo will, and
  fails when the process and its largest child together pass 450 MiB;
  and one aggregate `ci` check. Actions are pinned to commit hashes and every job has
  least-privilege permissions.
- **Browser tests** (`.github/workflows/e2e.yml`): `make up-replay` builds and starts the whole
  stack with Docker Compose on the clock frozen at the anchor date, answering model calls from the
  committed recordings, sets a password for the email and password journey, and runs the Playwright
  journeys with axe accessibility checks: signing in; adding an employee; a leave request that a
  manager approves in a second browser while the person who asked sees it arrive without a reload; a
  month's payroll that one HR user computes and submits and another finalizes from the inbox, before
  the employee reads the payslip; the talent pages (a goal check-in, a reaction, a 9-box move with
  the keyboard, a draft post), whose tests undo what they change; hiring; and policy answers: a
  policy uploaded, read and published, answers cited from it and from the leave policy, an
  abstention for a restricted policy that a manager's question answers, and the AI usage card; and
  Vera: an employee asks for casual leave from the drawer, reloads the page while the card waits,
  approves it, and the manager finds the request in the inbox, before the employee opens the run's
  Inspector and replays it; a manager's question about who is out next week and the on-call
  policy, answered by two specialists with a citation of the policy; AI screening: one HR user
  drafts a rubric and another approves it, the job is screened, the injected twin is flagged and
  scores no higher than its original, a quote lands on its highlight, blind mode hides every
  name, and a fairness audit reports; and Ask your data: the dashboards, the attrition question
  with its SQL and chart, a pin on the Command Center, a manager's answer limited to their part
  of the organisation, and the same chart in Vera's drawer. A final run cannot change, so
  the payroll journey runs once per database and asks for a reseed when this month's run is already
  final. The report and the stack's logs are kept when a run fails.
