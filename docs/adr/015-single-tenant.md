# ADR 015: One company per deployment

- Status: accepted
- Date: 2026-12-10

## Context
Verve models one company: its people, departments, policies and payroll rules. Serving many
companies from one database would add a tenant id to every table, query, index, policy, job and
test, for a need this project doesn't have.

## Decision
A deployment serves a single company. There is no tenant column; isolation inside the company
comes from roles, reporting lines and row-level security.

## Consequences
- Schemas, policies and queries stay simpler, and every test exercises the real model.
- A second company needs its own deployment and database.
- If multi-tenancy is ever needed, row-level security already gives the mechanism: a `tenant_id`
  column, a transaction-local setting and one more clause in each policy.

## Alternatives considered
- **A tenant column from day one**: more work in every module for no current user.
- **Schema per tenant**: strong isolation, but migrations and connection pools multiply.
