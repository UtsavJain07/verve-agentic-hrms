# Verve architecture

This is a living overview: each release extends it. It describes what exists in v0.2.0 and the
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
    BFF["route handlers: /api/auth/*, /api/proxy/*, /api/health"]
  end
  subgraph API["api: FastAPI"]
    SYS["system module: /health/live, /health/ready, /api/v1/meta"]
    MODS["modules: identity, org, audit, dashboard"]
    CORE["core: settings, logging, errors, middleware, clock, ids, db, redis, security, RLS context"]
  end
  PG[("PostgreSQL 18 + pgvector")]
  RD[("Redis 8, optional")]
  UI --> PAGES
  UI -->|same-origin fetch| BFF
  BFF -->|server-side HTTP| SYS
  BFF -->|server-side HTTP, bearer token| MODS
  SYS --> CORE
  MODS --> CORE
  CORE --> PG
  CORE -.-> RD
```

| Container | Local stack (`make up`) | Notes |
|---|---|---|
| web | `web` service, Next.js standalone server, port 3000 | non-root image |
| api | `api` service, one uvicorn worker, port 8000 | non-root image, `verve` command line |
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
  cli.py           verve serve | migrate | openapi | seed | users set-password
                   | db bootstrap | db preflight
  core/            cross-cutting building blocks (below)
  modules/
    system/        health and meta endpoints
    identity/      sign-in, sessions, password change, user administration
    org/           people, departments, locations, private records, pay, transfers, exits, org tree
    audit/         the audit log, its verification and per-person timelines
    dashboard/     the Command Center summary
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
| Audit log | HR and admins |

"Managers up the reporting line" is one indexed lookup in `reporting_closure`, a closure table
that a trigger keeps in step with each employee's manager and that refuses cycles. Row-level
security is enabled but not forced, because the owner role must be able to restore a backup; the
API runs as `verve_app` and refuses to start as a role that is a superuser, bypasses row-level
security or owns a protected table. Some steps need wider rights than the user's role, such as
revoking another user's sessions after an admin deactivates them; they run as the database role
`system` for that step only, after the service has checked the user may take it.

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

### Demo company
`verve seed` creates a fictional company of 150 people in eight departments, with a reporting
hierarchy, job and pay history and private records. Names come from Faker with a fixed seed, and
dates count back from an anchor date, so the same seed and anchor produce identical rows. It
writes as the schema owner and records one audited event. `--if-empty` does nothing when people
exist (the stack runs it on every start); `--reset` replaces the company, its sessions and the
audit log.

### Health and metadata
| Endpoint | Purpose |
|---|---|
| `GET /health/live` | the process is up; never touches the database |
| `GET /health/ready` | database reachable with a safe role, migrations at head, Redis state; `200` when ready or degraded, `503` when not ready, with each check's status and latency |
| `GET /api/v1/meta` | name, version, commit, profile and clock information |

## Data
### Database roles
| Role | Can log in | Purpose |
|---|---|---|
| `verve_owner` | yes | owns the schemas and tables; used only by migrations and maintenance |
| `verve_app` | yes | the API's runtime role: no superuser rights, no `BYPASSRLS`, owns nothing |
| `analytics_owner` | no | will own the read-only analytics views |
| `verve_analytics` | no | will be entered with `SET LOCAL ROLE` to run validated analytics queries |

Readiness fails if the API connects as a superuser or a role that bypasses row-level security.
Roles are created by `verve db bootstrap`, which needs an admin connection that the API never
holds. `verve db preflight` checks a new server (PostgreSQL 18, `uuidv7()`, pgvector 0.8 or later,
`btree_gist`) before anything is deployed to it.

### Schemas
| Schema | Owner | Holds |
|---|---|---|
| `app` | `verve_owner` | domain tables: users and sessions, people, departments, locations, private records, pay and job history, the reporting closure, idempotency keys |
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
  departments, the audit log for HR and admins, and users and roles for admins. Navigation and
  actions follow the signed-in user's permissions; the API decides regardless.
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
  dependencies with uv; the web image runs Next.js's standalone server.
- **CI** (`.github/workflows/ci.yml`): backend lint, types and tests against PostgreSQL 18 with
  pgvector and Redis; frontend lint, types, tests and build; an API-client drift check; image builds,
  pushed to GitHub Container Registry from `main`; and one aggregate `ci` check. Actions are pinned
  to commit hashes and every job has least-privilege permissions.
- **Browser tests** (`.github/workflows/e2e.yml`): builds and starts the whole stack with Docker
  Compose, sets a password for the email and password journey, and runs the Playwright journeys
  (signing in, adding an employee) with axe accessibility checks; the report and the stack's logs
  are kept when a run fails.
