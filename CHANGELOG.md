# Changelog

All notable changes to Verve are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[0.1.0]: https://github.com/UtsavJain07/verve-agentic-hrms/releases/tag/v0.1.0
