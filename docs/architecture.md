# Verve architecture

This is a living overview: each release extends it. It describes what exists in v0.1.0 and the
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
    BFF["route handlers: /api/health, /api/proxy/*"]
  end
  subgraph API["api: FastAPI"]
    SYS["system module: /health/live, /health/ready, /api/v1/meta"]
    CORE["core: settings, logging, errors, middleware, clock, ids, db, redis"]
  end
  PG[("PostgreSQL 18 + pgvector")]
  RD[("Redis 8, optional")]
  UI --> PAGES
  UI -->|same-origin fetch| BFF
  BFF -->|server-side HTTP| SYS
  SYS --> CORE
  CORE --> PG
  CORE -.-> RD
```

| Container | Local stack (`make up`) | Notes |
|---|---|---|
| web | `web` service, Next.js standalone server, port 3000 | non-root image |
| api | `api` service, one uvicorn worker, port 8000 | non-root image, `verve` command line |
| migrate | one-shot `verve db bootstrap && verve migrate` | the only step that holds database admin credentials |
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
  cli.py           verve serve | migrate | openapi | db bootstrap | db preflight
  core/            cross-cutting building blocks (below)
  modules/system/  health and meta endpoints
  ops/             database bootstrap, migrations and preflight checks
backend/migrations Alembic (async); later releases keep row-level security policies here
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
| Schema | Owner | Will hold |
|---|---|---|
| `app` | `verve_owner` | domain tables |
| `audit` | `verve_owner` | the append-only audit log (the runtime role may only insert and read) |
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
