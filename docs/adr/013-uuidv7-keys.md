# ADR 013: UUIDv7 primary keys, assigned by the application

- Status: accepted
- Date: 2026-12-10

## Context
Primary keys appear in URLs and API responses. Sequential integers there reveal how many
employees, requests or payslips exist and invite guessing. Random UUIDv4 keys hide that but
scatter inserts across B-tree indexes. Verve also needs reproducible runs: tests, recorded model
calls and evaluations must see the same ids every time, which is impossible when the database
invents ids at random.

## Decision
- Every table's primary key is a UUIDv7 ([RFC 9562](https://www.rfc-editor.org/rfc/rfc9562)): a
  48-bit millisecond timestamp, then a counter and random bits. Keys are time-ordered and hard to
  guess.
- The application assigns every key through `IdFactory` (`core/ids.py`), which takes its
  timestamp from the application `Clock` and, when the clock is frozen, its random bits from a
  seeded generator. Each process uses its own named stream, so two processes never produce the
  same sequence.
- PostgreSQL 18's built-in `uuidv7()` is the column default only as a fallback for rows inserted
  outside the application.
- People-facing references use readable codes instead (for example `EMP-1042`), added with the
  modules that need them.

## Consequences
- Inserts stay close to the end of the index, and keys sort by creation time.
- The same seed and anchor date reproduce the same ids, so test runs and recorded fixtures
  are stable.
- A UUID takes 16 bytes instead of 8, which is acceptable at this scale.
- The creation time is visible inside the id; it is not treated as a secret.

## Alternatives considered
- **`bigint` identity columns**: compact and fast, but enumerable in URLs.
- **UUIDv4**: unguessable, but random index inserts and no time order.
- **Database-generated UUIDv7 only**: simpler, but not reproducible in tests.
