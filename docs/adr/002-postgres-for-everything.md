# ADR 002: PostgreSQL for data, vectors, search, jobs, checkpoints and audit

- Status: accepted
- Date: 2026-12-10

## Context
Verve needs relational data with strong integrity, vector search for policy documents, full-text
search, a durable job queue, checkpoints for long-running copilot runs and a tamper-evident audit
log. Each could use a specialised system (a vector database, a message broker, a document store),
but every extra service costs memory, operations and money, and the live demo must run on free
tiers.

## Decision
Use PostgreSQL 18 for everything that must be durable:
- relational data, with integrity enforced by constraints, exclusion constraints and triggers;
- vectors with the pgvector extension (HNSW indexes) and full-text search with `tsvector`;
- background jobs in a PostgreSQL-backed queue, created through a transactional outbox;
- copilot checkpoints and run events;
- the hash-chained audit log;
- access control with row-level security, which then applies to every one of the above.

Redis is optional: it accelerates rate limits and pub/sub when present, and in-process fallbacks
take over when it is absent.

## Consequences
- One database to back up, migrate, secure and reason about. Data, its vectors and its jobs change
  in the same transaction, so there is no dual-write problem.
- Row-level security protects retrieval and analytics too, not only ordinary queries.
- The database is a shared bottleneck; large-scale vector workloads would eventually outgrow a
  single PostgreSQL instance. That scale is far beyond this project's needs.
- The managed host must offer PostgreSQL 18, pgvector 0.8 or later and `btree_gist`; the
  `verve db preflight` command checks this before anything is deployed.

## Alternatives considered
- **A dedicated vector database (for example Qdrant)**: excellent search features, but a second
  datastore whose access control would have to mirror PostgreSQL's.
- **Celery or arq with a Redis broker**: mature job queues, but jobs could not commit atomically
  with the data that triggers them, and Redis would become mandatory.
