# Verve

**Every person, one piece of the whole.**

Verve is an open-source HR system for a growing company (people, time and leave, payroll,
recruiting, performance) with an AI copilot, **Vera**, built around one rule:
**AI proposes, people decide.**

[![ci](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-E07A5F.svg)](LICENSE)

> **Status: v0.3.0, Time, Leave and Approvals.** Verve is built in the open, one tested version
> at a time. On top of sign-in, roles and the organisation (a fictional company of 150 people that
> you can explore as five different people), this release adds attendance, leave backed by a
> ledger, approvals that find the right person, live notifications and a background worker.
> Payroll, recruiting and the AI layer arrive in the versions listed under [Roadmap](#roadmap).
> All people and companies in Verve are fictional.

## What Verve is designed to show
- **Human-approved AI.** Vera, a LangGraph copilot, can read and propose, but every change it
  wants to make waits for a person to approve it.
- **Row-level security under every surface.** PostgreSQL policies decide which rows a user may
  see, beneath the pages, the copilot's tools, retrieval, text-to-SQL and the MCP server, so a bug
  or a generated query can't widen access.
- **Your AI client, your permissions.** An MCP server lets tools such as Cursor connect with a
  personal, scoped access token.
- **Measured, not claimed.** VerveBench, an evaluation suite, gates CI; every number in this
  README will come from a report that names its commit.
- **A backend built not to fail.** Ledgers, database constraints, idempotency keys, optimistic
  locking and durable runs, plus clear degraded modes when a dependency is down.
- **$0 to run.** Open-source components and free tiers only.

## What works today (v0.3.0)
| Area | Included |
|---|---|
| Sign-in | a role picker with five demo people (in development and demo setups) and an email and password form; Argon2id passwords; 15-minute access tokens and rotating refresh tokens with reuse detection, kept in an encrypted httpOnly cookie by the web server; sign-in rate limits and account lockout |
| Access | four roles (employee, manager, HR, admin) with a tested permission matrix, and PostgreSQL row-level security on every table, so the database itself refuses rows a user may not see; pay is visible only to the person and HR, or to an admin through an audited break-glass read |
| Organisation | a people directory with search and filters, a mosaic of everyone, profiles (overview, job and pay, private details, timeline), hiring, transfers and exits with effective-dated history, departments and an org chart of the whole company |
| Audit | every change recorded in a SHA-256 hash-chained audit log, an audit viewer that verifies the chain, and per-person timelines |
| Time | clocking in and out (office or home), a month heatmap of your days, corrections for missed punches that go through an approval, a nightly job that closes forgotten punches, holidays per office, and a team board for managers and HR |
| Leave | balances kept as an insert-only ledger (monthly accrual, joiner proration, year-end expiry, HR adjustments), a live preview that skips weekends and holidays, half days, cancelling before the leave starts and withdrawing the rest after; the database itself refuses overlapping requests, and colleagues see who is out, never why |
| Approvals | one engine for leave and attendance corrections: the manager decides, or their manager when the manager is away, or HR; nobody decides their own request; a 48-hour target with reminders; an inbox with an impact brief, keyboard shortcuts and bulk approval |
| Notifications | in-app notifications that arrive live over server-sent events, email preferences, and a mock email outbox that admins can read (no email leaves the system) |
| Background jobs | a worker fed by a transactional outbox, so a change that commits never loses its notification and one that rolls back never sends one; idempotent consumers, nightly and hourly jobs, and an admin view of failed jobs with retry |
| App | the Command Center home page (with who is out today, your approvals and your balances), a ⌘K command palette, navigation that follows your role, and admin pages for users and roles, jobs and the email outbox |
| Platform | FastAPI with [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem responses, `Idempotency-Key` and `If-Match` on writes, PostgreSQL 18 with pgvector and least-privilege roles, a procrastinate job queue in PostgreSQL, optional Redis, Next.js 16 with the Verve design system, a deterministic seeded company, Docker Compose, and CI that includes browser tests with accessibility checks |

## Architecture
```mermaid
flowchart LR
  B[Browser] -->|same-origin requests<br/>and a live stream| W["web: Next.js 16<br/>pages + backend-for-frontend"]
  W -->|server-side calls| A["api: FastAPI<br/>REST, stream, health"]
  A --> P[("PostgreSQL 18 + pgvector<br/>data, outbox, job queue")]
  K["worker: procrastinate<br/>outbox relay, jobs, schedules"] --> P
  K -.->|realtime events| R[("Redis 8, optional")]
  R -.-> A
```
The browser only ever talks to the web app. Its route handlers call the API on the server side
and keep the session's tokens in an encrypted httpOnly cookie, out of reach of page scripts. The
API is a modular monolith: one deployable with strict module boundaries, and PostgreSQL
row-level security checks every query again beneath the code. A change and the events it raises
are written in one transaction; the worker turns those events into jobs (notifications, emails)
and tells the API process that holds a person's live stream, through Redis or, without it,
PostgreSQL `LISTEN`/`NOTIFY`. Read
[docs/architecture.md](docs/architecture.md) and the [architecture decision records](docs/adr/).

## Quick start
You need Docker with Compose v2 and `make`.
```bash
git clone https://github.com/UtsavJain07/verve-agentic-hrms.git
cd verve-agentic-hrms
make up
```
`make up` creates a local `.env` with freshly generated secrets, builds the images, starts
Postgres, Redis, the API, the background worker and the web app, applies the migrations, seeds the
demo company and waits until everything is healthy. Then open http://localhost:3000/login and pick a person:

| Person | Role | Sees |
|---|---|---|
| Priya Nair | employee | the directory and who is out, plus their own private details, job history, pay, attendance and leave |
| Arjun Mehta | manager | also the private details, job history, attendance and leave of everyone below them (never their pay), and an approvals inbox with three requests waiting |
| Meera Iyer, Rohan Kulkarni | HR | everyone's records and pay and the audit log; can hire, transfer and record exits, manage leave types and adjust balances, and decide when no manager can |
| Kabir Shah | admin | what HR sees except pay, plus users and roles, failed jobs and the mock email outbox; pay only through an audited break-glass read |

| URL | What |
|---|---|
| http://localhost:3000 | landing page |
| http://localhost:3000/app | the Command Center (after signing in) |
| http://localhost:3000/app/people | the directory; also `/app/people/mosaic`, `/app/org` and `/app/departments` |
| http://localhost:3000/app/attendance | clock in and out and your month at a glance; also `/app/attendance/team` |
| http://localhost:3000/app/leave | balances, applying with a live preview and your requests; also `/app/leave/calendar` |
| http://localhost:3000/app/approvals | the approvals inbox |
| http://localhost:3000/status | live system status (web, API, database, migrations, Redis, background jobs) |
| http://localhost:8000/health/ready | the API's readiness report |

The seeded people have no passwords. To try the email and password form, give one a password
with `make set-password EMAIL=priya.nair@example.com` (it asks for one, 15 characters or more).

`make down` stops the stack and keeps its data; `make destroy` also deletes the database volume.
Ports and the compose project name can be changed in `.env` (see [.env.example](.env.example)).

## Development
For work outside containers you also need [uv](https://docs.astral.sh/uv/), Node.js 22+ and pnpm.

| Command | Does |
|---|---|
| `make install` | install backend (uv) and frontend (pnpm) dependencies |
| `make dev` | database and Redis in Docker; the API and the web app on your machine with live reload, and the background worker |
| `make lint` / `make fmt` | ruff and eslint / format the backend |
| `make types` | mypy (strict) and TypeScript |
| `make test` | fast tests: backend unit and property tests, frontend unit tests |
| `make test-int` | backend integration tests against real Postgres and Redis containers |
| `make seed` | replace the local demo company with a freshly seeded one |
| `make set-password EMAIL=...` | set a user's password for the email and password form |
| `make gen-api` | regenerate the typed frontend client from the API's OpenAPI schema |
| `make e2e` / `make lighthouse` | browser smoke tests and a Lighthouse audit against a running stack |
| `make help` | every command |

## Project layout
```
backend/     the API and the worker: FastAPI app (src/verve), jobs, Alembic migrations, tests
evals/       VerveBench, the evaluation suite (its fixed test date lives in anchor.yaml)
frontend/    the Next.js web app and its server-side route handlers
infra/       Dockerfiles, the compose stack and helper scripts
docs/        architecture overview and decision records
```

## Roadmap
| Version | Theme |
|---|---|
| v0.1.0 | Foundations |
| v0.2.0 | Identity, role-based access, row-level security and the organisation |
| **v0.3.0** | **Time, leave and approvals** (this release) |
| v0.4.0 | Payroll, performance and announcements |
| v0.5.0 | Recruiting, careers page and onboarding |
| v0.6.0 | LLM gateway and knowledge retrieval with citations |
| v0.7.0 | Vera, the copilot, with human-in-the-loop approvals |
| v0.8.0 | AI-assisted recruiting and analytics |
| v0.9.0 | MCP server and guardrails |
| v0.10.0 | Quality, observability and resilience |
| v1.0.0 | Launch: live demo, polish and documentation |

The [changelog](CHANGELOG.md) records what each release added.

## Security
Please report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## License
[MIT](LICENSE)
