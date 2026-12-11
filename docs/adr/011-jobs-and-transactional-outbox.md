# ADR 011: A PostgreSQL job queue and a transactional outbox

- Status: accepted
- Date: 2026-12-10

## Context
From v0.3 many actions need work done after the request that caused them: an approver is
notified when someone applies for leave, a mock email is written, the employee hears the
decision. Other work runs on a schedule: monthly leave accrual, year-end expiry, closing
forgotten punches, reminders, exits that take effect on their date.

The obvious approach writes the change, commits, then publishes a message to a queue. That is a
dual write: if the process dies between the commit and the publish, the leave request exists but
nobody is ever told. Publishing first is worse: the message can describe a change that then rolls
back. The work also has to survive restarts and be retried when it fails, and Verve should not
need a second datastore for it: Redis is optional (ADR 002).

## Decision
- **Jobs live in PostgreSQL**, with procrastinate in its own `procrastinate` schema. `verve
  worker` runs the job workers and the periodic tasks in one process (the `worker` service in
  compose). A job is a row, so it survives restarts, failed jobs are kept for an admin view with
  a retry button, and a periodic task retries jobs left running by a worker that died.
- **Services record domain events in the same transaction as the change.** `record_event()`
  inserts a row into `domain_events`, so the change and its event commit or roll back together.
- **A relay moves events to the queue.** It runs in the worker, wakes on `LISTEN verve_outbox`
  (an insert trigger sends a payload-free `NOTIFY`, delivered only when the transaction commits)
  and also sweeps every 5 seconds in case a wake-up is missed. It claims up to 100 unpublished
  events with `FOR UPDATE SKIP LOCKED`, defers one job per consumer and event, then marks the
  events published.
- **Delivery is at least once, so consumers are idempotent.** If the relay dies after deferring
  but before marking, the events go out again; unique keys (one notification per event and
  recipient, one email per event and address) turn the repeat into a no-op. Periodic jobs are
  idempotent per period the same way: one accrual entry per employee, leave type and month.
- **LISTEN needs a direct connection.** The relay and the queue use `DATABASE_URL_DIRECT`, never a
  transaction pooler, which drops `LISTEN` and session state.

## Consequences
- No lost notification and no notification for a change that never happened. A test stops the
  relay between deferring and marking, restarts it, and checks the approver is notified exactly
  once.
- Every consumer must be safe to run twice, and its tests run it twice.
- A notification usually goes out within a second of the commit, and within about 5 seconds if a
  wake-up is lost.
- The worker is one more process (about 100 MB). If it is down, jobs wait in the database and run
  when it returns; readiness reports the `jobs` check as degraded rather than failing.
- Throughput is limited by what PostgreSQL can do, far beyond the few events a minute an HR
  system produces.

## Alternatives considered
- **Celery or RQ with Redis**: a second datastore to run and keep durable, and the dual write is
  still there without an outbox.
- **arq**: async and light, but Redis-only and not durable by default.
- **Publishing after commit, without an outbox**: simpler, and loses events on a crash.
- **Database triggers that do the work**: logic hidden in SQL, hard to test, retry and observe.
