# ADR 001: A modular monolith

- Status: accepted
- Date: 2026-12-10

## Context
Verve covers many domains: people and organisation, time, leave, payroll, recruiting,
performance, knowledge and an AI layer. One developer builds and runs it, and the live demo must
fit free hosting tiers with little memory. The domains still need firm boundaries, because the
same business rule (for example, how a leave balance is computed) must not be reimplemented by
the web pages, the copilot's tools and the MCP server.

## Decision
Build the API as one deployable FastAPI application organised as modules
(`backend/src/verve/modules/<domain>/`). Each module owns its tables, Pydantic schemas, service
functions and router. Modules call each other only through service functions, never through
another module's tables. Cross-cutting building blocks (settings, logging, errors, database
sessions, clock and ids) live in `core/`.

## Consequences
- One process to build, test, deploy and observe, which fits a single developer and free hosts.
- Business rules live in services that every entry point shares: REST routers now, and the
  copilot's tools and the MCP server later.
- Transactions can span modules where the domain needs it (for example, hiring a candidate creates
  an employee and an onboarding checklist atomically).
- Boundaries are kept by convention and review rather than by the network, so they need
  discipline; reading another module's tables is treated as a defect.
- A module can still be extracted into its own service later, because its interface is already
  its service functions.

## Alternatives considered
- **Microservices**: independent scaling and deployment, at the cost of distributed transactions,
  more infrastructure and more memory than free tiers allow. Not justified at this scale.
- **A single flat application**: quick to start, but business rules leak across features and the
  AI tools would end up duplicating them.
