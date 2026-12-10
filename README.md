# Verve

**Every person, one piece of the whole.**

Verve is an open-source HR system for a growing company (people, time and leave, payroll,
recruiting, performance) with an AI copilot, **Vera**, built around one rule:
**AI proposes, people decide.**

[![ci](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-E07A5F.svg)](LICENSE)

> **Status: v0.1.0, Foundations.** Verve is built in the open, one tested version at a time.
> This release is the platform skeleton: the API, the database and its roles, the design system,
> the local stack and CI. The HR modules and the AI layer arrive in the versions listed under
> [Roadmap](#roadmap). All people and companies in Verve are fictional.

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

## What works today (v0.1.0)
| Area | Included |
|---|---|
| API | FastAPI app factory, typed settings profiles, JSON logs with request ids and redaction, [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) `application/problem+json` errors, security headers, `/health/live`, `/health/ready` and `/api/v1/meta` |
| Database | PostgreSQL 18 with pgvector; least-privilege roles (a migration owner, a runtime role without `BYPASSRLS`, analytics roles); async SQLAlchemy and Alembic; UUIDv7 keys; a frozen clock and seeded ids that make tests reproducible |
| Web | Next.js 16 with the Verve design system (dark "mosaic" theme and a light "porcelain" theme), an animated landing page, the app shell and a live system status page served through a backend-for-frontend proxy |
| Tooling | Docker images, a Docker Compose stack, a Makefile, pre-commit hooks with secret scanning, and GitHub Actions CI that also checks the typed API client is up to date |

## Architecture
```mermaid
flowchart LR
  B[Browser] -->|same-origin requests| W["web: Next.js 16<br/>pages + backend-for-frontend"]
  W -->|server-side calls| A["api: FastAPI<br/>REST, health, meta"]
  A --> P[("PostgreSQL 18 + pgvector")]
  A -.->|optional| R[("Redis 8")]
```
The browser only ever talks to the web app. Its route handlers call the API on the server side,
so later versions can keep session tokens in httpOnly cookies, out of reach of page scripts. The
API is a modular monolith: one deployable with strict module boundaries. Read
[docs/architecture.md](docs/architecture.md) and the [architecture decision records](docs/adr/).

## Quick start
You need Docker with Compose v2 and `make`.
```bash
git clone https://github.com/UtsavJain07/verve-agentic-hrms.git
cd verve-agentic-hrms
make up
```
`make up` creates a local `.env` with freshly generated secrets, builds the images, starts
Postgres, Redis, the API and the web app, applies the migrations and waits until everything is
healthy. Then open:

| URL | What |
|---|---|
| http://localhost:3000 | landing page |
| http://localhost:3000/status | live system status (web, API, database, migrations, Redis) |
| http://localhost:3000/app | the app shell |
| http://localhost:8000/health/ready | the API's readiness report |

`make down` stops the stack and keeps its data; `make destroy` also deletes the database volume.
Ports and the compose project name can be changed in `.env` (see [.env.example](.env.example)).

## Development
For work outside containers you also need [uv](https://docs.astral.sh/uv/), Node.js 22+ and pnpm.

| Command | Does |
|---|---|
| `make install` | install backend (uv) and frontend (pnpm) dependencies |
| `make dev` | database and Redis in Docker; the API and the web app on your machine with live reload |
| `make lint` / `make fmt` | ruff and eslint / format the backend |
| `make types` | mypy (strict) and TypeScript |
| `make test` | fast tests: backend unit and property tests, frontend unit tests |
| `make test-int` | backend integration tests against real Postgres and Redis containers |
| `make gen-api` | regenerate the typed frontend client from the API's OpenAPI schema |
| `make e2e` / `make lighthouse` | browser smoke tests and a Lighthouse audit against a running stack |
| `make help` | every command |

## Project layout
```
backend/     the API: FastAPI app (src/verve), Alembic migrations, tests
evals/       VerveBench, the evaluation suite (its fixed test date lives in anchor.yaml)
frontend/    the Next.js web app and its server-side route handlers
infra/       Dockerfiles, the compose stack and helper scripts
docs/        architecture overview and decision records
```

## Roadmap
| Version | Theme |
|---|---|
| **v0.1.0** | **Foundations** (this release) |
| v0.2.0 | Identity, role-based access, row-level security and the organisation |
| v0.3.0 | Time, leave and approvals |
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
