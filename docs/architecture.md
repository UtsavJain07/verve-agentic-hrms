# Verve architecture

This is a living overview: each release extends it. It describes what exists in v0.3.0 and the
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
7. **$0 to run**: open-source components and free tiers.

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
    MODS["modules: identity, org, audit, dashboard, time, leave, approvals, notifications, admin"]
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
| api | `api` service, one uvicorn worker, port 8000 | non-root image, `verve` command line |
| worker | `worker` service, `verve worker` from the API image | the job queue and the outbox relay; no port; the API's readiness reports its heartbeat |
| migrate | one-shot `verve db bootstrap && verve migrate && verve seed --if-empty` | the only step that holds database admin credentials; seeds the demo company into an empty database |
| db | `pgvector/pgvector:pg18` | data in a named volume |
| redis | `redis:8-alpine` | no persistence; optional for the API |

## Backend
### Modular monolith (ADR 001)
The API is one deployable organised as modules. Each module owns its tables, schemas, service
functions and router, and other modules use it only through its service functions, so a business
rule exists in exactly one place. REST routers, and later the copilot's tools and the MCP server,
all call the same services.

```
backend/src/verve/
  main.py          create_app(): middleware, error handlers, routers, lifespan
  cli.py           verve serve | worker | migrate | openapi | seed | users set-password
                   | db bootstrap | db preflight
  core/            cross-cutting building blocks (below)
  jobs/            the job queue's tasks and schedules, the outbox relay and `verve worker`
  modules/
    system/        health and meta endpoints
    identity/      sign-in, sessions, password change, user administration
    org/           people, departments, locations, private records, pay, transfers, exits, org tree
    audit/         the audit log, its verification and per-person timelines
    dashboard/     the Command Center summary
    time/          attendance, clocking in and out, corrections, holidays
    leave/         leave types, the ledger, requests, the preview, availability
    approvals/     the approval engine, the inbox, impact briefs and reminders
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
| Middleware | a request id on every request and response (`X-Request-ID`), one access-log line per request, and security headers (`nosniff`, no referrer, no framing, a deny-all content security policy, HSTS in deployed profiles) |
| Clock and ids | see [Determinism](#determinism) |
| Database | an async SQLAlchemy engine over psycopg 3 with pre-ping and short timeouts, and one transaction per request |
| Redis | optional; a connector that reports `ok`, `error` or `disabled`, and counters that fall back to memory when Redis is unreachable |
| Broker | sends tiny realtime events (such as "notification 42 for user 7") to a user's open streams in whichever API process holds them: Redis pub/sub when Redis is configured, otherwise PostgreSQL `LISTEN`/`NOTIFY` on a direct connection, and in memory in tests |
| Working days | half-day slots and the working-day calculator (weekends and an office's holidays skipped), as pure functions |
| Security | Argon2id password hashing, access and refresh tokens, the signed client IP (see [Identity and sessions](#identity-and-sessions)) |
| RLS context | sets each transaction's user, employee and role for row-level security (see [Permissions and row-level security](#permissions-and-row-level-security)) |
| HTTP contracts | cursor pagination, `ETag` / `If-Match` on updates (`428` without it, `412` when stale), `Idempotency-Key` on creates (a retry replays the first response; another body with the same key is a `422`) |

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
| Approvals | the person who asked, the approver, HR and admins |
| Notifications and email preferences | the user alone |
| Audit log | HR and admins |
| Mock email outbox | admins |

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
- **People and their users stay in step.** An exit dated today or earlier deactivates the
  person's user and ends their sessions (someone on notice keeps signing in until they leave),
  and a new work email becomes the sign-in email. HR may not change users directly, so these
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
entity, before and after, with secrets and unmasked identifiers left out), and the request id.
Rows are chained when their transaction commits: a deferred constraint trigger takes a lock,
reads the head of the chain and stores `hash = sha256(previous hash || canonical row)`. The
runtime role may insert only its own columns and never update or delete, and `GET /audit/verify`
recomputes the chain and names the first row that does not match. A person's timeline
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
  job, which an admin can retry from the jobs view (the retry is audited).
- **The job queue** is procrastinate, in its own `procrastinate` schema: jobs are rows in
  PostgreSQL, so there is no separate broker to run and they are backed up with everything else.
  Periodic jobs, at company times: leave accrual every night at 00:05 (each month is credited once, so a
  missed night is made up the next day), the year-end expiry on 1 January, closing forgotten
  punches at 00:15, exits dated today at 00:20, approval reminders every hour, and pruning at
  03:00 (idempotency keys after a day, published events and succeeded jobs after a week). Every 5
  minutes, jobs whose worker stopped sending heartbeats go back in the queue. Each job works on the
  period of the time it was scheduled for, so a late or repeated run is harmless.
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
plans for the coming weeks and three requests waiting in a manager's inbox. Names come from Faker
with a fixed seed, and dates count back from an anchor date, so the same seed and anchor produce
identical rows. It writes as the schema owner and records one audited event. `--if-empty` does
nothing when the company exists, except add the time and leave part to a seeded company that
lacks it (the stack runs it on every start); `--reset` replaces the company, its sessions and the
audit log.

### Health and metadata
| Endpoint | Purpose |
|---|---|
| `GET /health/live` | the process is up; never touches the database |
| `GET /health/ready` | database reachable with a safe role, migrations at head, Redis state, and `jobs`: a background worker's heartbeat within the last minute; `200` when ready or degraded (Redis down, or no worker running: jobs then wait in the database), `503` when not ready, with each check's status and latency |
| `GET /api/v1/meta` | name, version, commit, profile and clock information |

## Data
### Database roles
| Role | Can log in | Purpose |
|---|---|---|
| `verve_owner` | yes | owns the schemas and tables; used only by migrations and maintenance |
| `verve_app` | yes | the runtime role of the API and the worker: no superuser rights, no `BYPASSRLS`, owns nothing |
| `analytics_owner` | no | will own the read-only analytics views |
| `verve_analytics` | no | will be entered with `SET LOCAL ROLE` to run validated analytics queries |

Readiness fails if the API connects as a superuser or a role that bypasses row-level security,
and the worker refuses to start as one.
Roles are created by `verve db bootstrap`, which needs an admin connection that the API never
holds. `verve db preflight` checks a new server (PostgreSQL 18, `uuidv7()`, pgvector 0.8 or later,
`btree_gist`) before anything is deployed to it.

### Schemas
| Schema | Owner | Holds |
|---|---|---|
| `app` | `verve_owner` | domain tables: users and sessions, people, departments, locations, private records, pay and job history, the reporting closure, idempotency keys; attendance, holidays, leave types, the leave ledger, requests and availability, approvals; the event outbox, notifications and the mock email outbox |
| `audit` | `verve_owner` | the hash-chained audit log (the runtime role may only insert and read) |
| `ai` | `verve_owner` | agent runs, model calls, evaluation results |
| `analytics` | `analytics_owner` | read-only views for analytics |
| `procrastinate`, `langgraph` | `verve_owner` | job queue and agent checkpoints |

Every table gets a UUIDv7 `id`, `created_at` and `updated_at` set by the application, and a
`version` column for optimistic locking.

## Frontend
- **Next.js 16 with the App Router and strict TypeScript** (ADR 010): server components render
  shells and first paint, client components handle interaction.
- **Backend-for-frontend.** The browser calls only same-origin route handlers. `/api/proxy/*`
  forwards to the API on the server side with a header allowlist, a timeout and a
  `problem+json` 502 when the API is unreachable.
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
- **Pages.** `/login` (a role picker of the demo people, and an email and password form), and
  under `/app`: the Command Center, the people directory and mosaic, profiles, the org chart,
  departments, attendance and the team board, leave and the team calendar, the approvals inbox,
  the audit log for HR and admins, and users and roles, failed jobs and the email outbox for
  admins. Navigation and actions follow the signed-in user's permissions; the API decides
  regardless.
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
- **Motion with a purpose.** Balance rings fill, the approval stamp lands with a small spring
  before the card leaves, and the attendance heatmap and the leave range picker share one CSS
  tile grid that the arrow keys move through. Everything that moves has a still version for reduced motion, and
  drawers and dialogs load their code only when first opened.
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
- **Security headers.** A content security policy (same-origin scripts, styles, images, fonts
  and connections; no framing), HSTS outside development, `nosniff`, no referrer and a
  restrictive permissions policy.

## Delivery
- **Images**: multi-stage, non-root, with health checks. The API image installs locked
  dependencies with uv; the worker runs the same image as `verve worker`, without the container
  health check (the API's `jobs` readiness check reports its heartbeat instead); the web image
  runs Next.js's standalone server.
- **CI** (`.github/workflows/ci.yml`): backend lint, types and tests against PostgreSQL 18 with
  pgvector and Redis; frontend lint, types, tests and build; an API-client drift check; image builds,
  pushed to GitHub Container Registry from `main`; and one aggregate `ci` check. Actions are pinned
  to commit hashes and every job has least-privilege permissions.
- **Browser tests** (`.github/workflows/e2e.yml`): builds and starts the whole stack with Docker
  Compose, sets a password for the email and password journey, and runs the Playwright journeys
  (signing in, adding an employee, and a leave request that a manager approves in a second
  browser while the person who asked sees it arrive without a reload) with axe accessibility
  checks; the report and the stack's logs are kept when a run fails.
