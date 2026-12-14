# Verve

**Every person, one piece of the whole.**

Verve is an HR system for a growing company (people, time and leave, payroll,
recruiting, performance) with an AI copilot, **Vera**, built around one rule:
**AI proposes, people decide.**

[![ci](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml)
[![License: all rights reserved](https://img.shields.io/badge/license-all%20rights%20reserved-E07A5F.svg)](LICENSE)

> **Status: v0.6.0, LLM Gateway and Knowledge RAG.** Verve is built in the open, one tested version
> at a time. On top of sign-in, roles, the organisation (a fictional company of 150 people that you
> can explore as five different people), time, leave, approvals, payroll, performance,
> announcements, recruiting and onboarding, this release adds a policy library and answers from it:
> every sentence cited, checked against its sources before it is shown, and limited to what the
> person asking may read. Every model call goes through one gateway, and a fresh clone runs it all
> [with no keys](#running-with-no-keys). Payroll is
> [simplified and illustrative](#payroll-simplified-and-illustrative), the careers page is
> [a sandbox](#the-careers-page-is-a-sandbox), and the policies are
> [synthetic](#the-policy-library-is-synthetic). Vera, the copilot, arrives next (see
> [Roadmap](#roadmap)). All people and companies in Verve are fictional.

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

## What works today (v0.6.0)
| Area | Included |
|---|---|
| Sign-in | a role picker with five demo people (in development and demo setups) and an email and password form; Argon2id passwords; 15-minute access tokens and rotating refresh tokens with reuse detection, kept in an encrypted httpOnly cookie by the web server; sign-in rate limits and account lockout |
| Access | four roles (employee, manager, HR, admin) with a tested permission matrix, and PostgreSQL row-level security on every table, so the database itself refuses rows a user may not see; pay and payslips are visible only to the person and HR, or to an admin through an audited break-glass read |
| Organisation | a people directory with search and filters, a mosaic of everyone, profiles (overview, job and pay, private details, timeline), hiring, transfers and exits with effective-dated history, departments and an org chart of the whole company |
| Audit | every change recorded in a SHA-256 hash-chained audit log, an audit viewer that verifies the chain, and per-person timelines |
| Time | clocking in and out (office or home), a month heatmap of your days, corrections for missed punches that go through an approval, a nightly job that closes forgotten punches, holidays per office, and a team board for managers and HR |
| Leave | balances kept as an insert-only ledger (monthly accrual, joiner proration, year-end expiry, HR adjustments), a live preview that skips weekends and holidays, half days, cancelling before the leave starts and withdrawing the rest after; the database itself refuses overlapping requests, and colleagues see who is out, never why |
| Approvals | one engine for leave and attendance corrections (the manager decides, or their manager when the manager is away, or HR), payroll runs (an HR user other than the ones who prepared it), bank-account changes and job openings (HR); nobody decides their own request; a 48-hour target with reminders; an inbox with an impact brief, keyboard shortcuts and bulk approval |
| Payroll | salary structures; one rules file per financial year with a cited source for every number, checked at startup; a pure engine in decimal arithmetic for CTC splits, loss of pay, provident fund, state insurance, professional tax and new-regime income tax, checked against 13 payslips worked out by hand; runs that compute in the background with live progress, eight anomaly checks, review and a four-eyes finalize; final runs the database refuses to change |
| Payslips | earnings, deductions, employer contributions and the year's tax projection, with a print view; your own once a run is final; bank-account changes that HR approves, stored only masked |
| Performance | half-year review cycles, self and manager reviews with ratings, goals with key results and their progress, a 9-box grid that managers fill for their team by dragging or with the keyboard (nobody sees their own placement), and a grade ladder that tells promotions from demotions |
| Announcements | Markdown posts for everyone, departments or offices; scheduling, one pinned post, notifications for important ones, and reactions shown only as counts |
| Recruiting | job openings that HR approves; candidates from the careers page, referrals, sourcing or agencies; a pipeline from Applied to Hired moved by drag or keyboard, where every move is checked by the API and again by the database; resumes judged by their content and read by a separate, time-limited process; interviews with calendar invites; scorecards hidden until you submit yours; offers with letters from templates; and a hire that creates the employee, their user, pay and onboarding in one transaction. Hiring managers see only their own jobs' candidates |
| Careers | a public page of open jobs and an application form with a resume upload, rate limits and a hidden field for bots; [a sandbox](#the-careers-page-is-a-sandbox) by default |
| Onboarding | checklists from templates for everyone joining or leaving, with tasks for HR, IT, the manager and the person, due dates from the joining or last working day, and daily reminders for overdue tasks; a leaver's sign-in ends the night after their last day, which also completes their checklist's access task |
| Notifications | in-app notifications that arrive live over server-sent events, email preferences, and a mock email outbox that admins can read (no email leaves the system) |
| Background jobs | a worker fed by a transactional outbox, so a change that commits never loses its notification and one that rolls back never sends one; idempotent consumers, the payroll compute job, resume reading, nightly, hourly and five-minute jobs, and an admin view of failed jobs with retry |
| App | the Command Center home page (with who is out today, your approvals, your balances and the latest announcements), a ⌘K command palette, navigation that follows your role, and admin pages for users and roles, jobs and the email outbox |
| Policies | a policy library with an audience per policy (roles, departments, offices or everyone) and versions from draft to published and superseded, including versions that take effect on a later date; PDF, Word, Markdown or text uploads parsed, cut into passages, embedded and indexed in the background, each stage shown live with its counts, and a reason when a file can't be read; a viewer that lays every passage, with its contextual header and token count, over the policy's text |
| Policy answers | Ask policies, as a page or a drawer, streams an answer one sentence at a time; a sentence is shown only when it cites a source that holds its numbers and supports it, otherwise it is withheld and the answer says so; each citation opens the policy at its passage; when the library doesn't answer, the same "I can't find that" whatever exists, so an answer never hints at a document the asker may not read; search runs under the asker's row-level security; a search playground for HR and admins shows what each stage found and how it ranked |
| AI gateway | one gateway for every model call (chat from Groq, embeddings and reranking from Cloudflare Workers AI): free-limit quotas with a reserve for people's questions, failover within a tier, retries, circuit breakers, degraded answers when a model is down, a usage ledger and an AI usage card for HR and admins; a fake provider and recorded answers for running [with no keys](#running-with-no-keys) |
| Platform | FastAPI with [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem responses, `Idempotency-Key` and `If-Match` on writes, PostgreSQL 18 with pgvector (the image pinned to `pgvector/pgvector:0.8.7-pg18`) and least-privilege roles, a procrastinate job queue in PostgreSQL, optional Redis, an AI gateway to Groq and Cloudflare Workers AI with a fake provider and recorded answers for running without keys, Next.js 16 with the Verve design system, a deterministic seeded company, Docker Compose, and CI that includes browser tests with accessibility checks and a 512 MiB memory check |

## Payroll: simplified and illustrative
The payroll engine is a pure function of its inputs and of one rules file per financial year
(`backend/src/verve/modules/payroll/rules/FY2026-27.yaml`), where every number names its official
source ([ADR 012](docs/adr/012-deterministic-engines.md)). It shows how such an engine should be
engineered; it is **not tax advice**, and it simplifies in these stated ways:

- **Income tax** (Income-tax Act, 2025, tax year 2026-27):
  - Everyone is resident and on the new regime (s.202), with no income from a previous employer
    and no deduction beyond the ₹75,000 standard deduction.
  - Monthly tax (s.392) spreads the year's projected tax, less what was already deducted, over the
    months left; it is rounded to the rupee. Annual income and tax are rounded to ₹10 (s.516).
  - The year's income is projected as what was paid so far plus the months left at this month's
    full pay. A change the rules file dates later in the year, such as a new provident-fund
    ceiling, reaches the tax from the month it takes effect, and the monthly tax evens out then.
  - Once a person's last day is known, the projection stops at that month. Tax deducted earlier
    beyond the year's tax is not refunded through payroll (the person claims it in their return);
    the months left deduct nothing more.
  - The rebate (s.156) and the surcharge apply with their marginal relief, plus the 4% cess.
- **Wages** for provident fund and state insurance are read as basic pay, as the Labour Ministry's
  and EPFO's guidance on the Code on Social Security does (Verve pays no dearness or retaining
  allowance). A literal reading would also count the special allowance. A salary structure with
  basic below half of CTC, where the Code's add-back would apply, is refused rather than computed.
- **Provident fund:**
  - 12% from the employee and 12% from the employer, on wages up to the ceiling for everyone:
    ₹15,000 a month until 16 September 2026, ₹25,000 from 17 September 2026.
  - September 2026 is split by days as EPFO describes, with the month's wages spread evenly.
  - The employer's share is one line, because Verve does not record pension-scheme membership.
  - Insurance and administration charges are company costs, outside CTC and payslips.
- **Employer PF inside CTC.** The Standard structure (basic 50% of CTC, HRA 40% of basic) counts
  the employer's PF in CTC, a common choice. When the ceiling rose, the employer's share rose and
  the special allowance fell by the same amount, so take-home pay fell. EPFO cautions employers
  against recovering their share through CTC; Verve shows the effect instead of hiding it.
- **State insurance:** 0.75% and 3.25% of wages, each rounded up to the rupee, for people whose
  full-month wages are at most ₹21,000. Once covered, a person stays covered to the end of the
  contribution period (April–September, October–March). The employer's share is outside CTC.
- **Professional tax** follows the state of the person's office, on the month's earned gross:
  - Karnataka;
  - Maharashtra, its general schedule for everyone, because Verve does not record gender (the
    schedules differ only for low salaries);
  - none in Haryana.
- **Loss of pay** counts working days of unpaid leave or absence without leave; half-day
  shortfalls are not loss of pay. Pay is prorated by working days.
- **Not modelled:**
  - the Code on Wages' limit on total deductions in a month (Verve's own guard keeps net pay
    positive by carrying tax forward);
  - arrears, bonuses, reimbursements and loans;
  - the old regime and the year-end certificate (Form 130).

## The careers page is a sandbox
Anyone may open `/careers` and apply, so by default (`CAREERS_SANDBOX` unset or true) the form
keeps the demo safe:
- Both careers pages say the company is a demo and that nobody reads the applications.
- The form accepts only addresses at the reserved example domains (`example.com`, `example.net`,
  `example.org` and their subdomains, and names ending in `.example` or `.test`), so no real
  person's address enters the system.
- Requests are limited per client address, per job and per email address, a hidden field catches
  simple bots, and a bot or a repeat application gets the same answer as a new one.
- Nothing is emailed: candidates' emails, invites included, wait in the outbox that admins can read.

Every seeded resume is generated at seed time and opens with "SYNTHETIC RESUME. This person and
their history are fictional.", with fictional employers and no phone number, birth date or
photo. A real deployment sets `CAREERS_SANDBOX=false` to accept any address, and `COMPANY_NAME` to
name itself on the careers pages, in offer letters and in candidates' emails.

## Policy answers and the model gateway
Every model call in Verve goes through one gateway (`backend/src/verve/ai/llm`), and no model
runs inside Verve's own processes: chat comes from Groq, and embeddings and reranking from
Cloudflare Workers AI (`bge-small-en-v1.5` and `bge-reranker-base`), both on free plans
([ADR 006](docs/adr/006-embeddings-and-reranking-through-workers-ai.md)). The gateway knows each
model's free limits from a registry, waits for quota or moves to another model of the same tier,
retries with backoff, trips a circuit breaker on a failing endpoint, keeps 40% of every daily
limit for people's questions, and writes one usage row per call. It can also answer from
recordings ([ADR 009](docs/adr/009-record-and-replay.md)).

When a model is unavailable, answers degrade instead of failing. Without embeddings, search runs
on full-text alone; without the reranker, on the fused ranking with word overlap as the check;
without the chat model, the sources found stand as the answer, with a message. Each case is
flagged on the page and in the stored answer.

## Running with no keys
- **A fresh clone needs no account.** `make env` (which `make up` runs) writes `LLM_MODE=fake`
  into a new `.env`, so the whole stack, the seeded policy library included, runs on the fake
  provider: deterministic stand-ins that quote the policies word for word, embed by hashing words
  and score by word overlap. Ask policies says "Demo models" above the conversation.
- **Recorded answers.** `make up-replay` starts the stack on the anchor date in
  `evals/anchor.yaml` and answers model calls from the recordings committed in `evals/cassettes`,
  as the browser tests in CI do; Ask policies says "Replayed answers". A question that was not
  recorded fails rather than being answered some other way. Run `make destroy` first if the
  database was seeded on another day.
- **Live models.** Create a Groq API key and a Cloudflare API token limited to Workers AI (both
  free), put `GROQ_API_KEY`, `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` in `.env`, set
  `LLM_MODE=live` and run `make up` again. `.env.example` documents every AI setting, such as
  `RERANKER_ENABLED` and the daily token budgets.
- A `.env` from an earlier release keeps its mode, and an unset `LLM_MODE` means `live`: without
  keys, every answer then degrades to its sources. Add `LLM_MODE=fake` to such a file.

## The policy library is synthetic
The seeded library holds 15 policies of Azulejo Labs, the fictional company of the demo: leave,
attendance and working hours, remote work, travel and expenses, the code of conduct, benefits, a
payroll FAQ, IT security, on-call, the manager handbook, compensation guidelines, the holiday
calendar, a new joiner guide, the prevention of sexual harassment and the Pune office guide. They
were written for the demo, each opens with a line saying it is synthetic, and they agree with the
seeded leave types, holidays and payroll rules. Two have a second version (the leave policy's is
in force, the remote work policy's takes effect after the anchor date), and four are restricted:
the on-call policy to Engineering, the manager handbook to managers, the compensation guidelines
to HR and the Pune office guide to that office. Most are Markdown; the travel and compensation
policies are Word documents and the benefits guide a PDF, built by code at seed time, so the
repository holds no binary file. They are not advice on any real company's policies.

## Evaluations
`evals/` holds VerveBench's first suite, `rag`: questions about the policy library, each with the
passages that answer it and the key facts an answer must state, or, for a question no policy
covers or a policy the asker may not read, what must not appear.
- **Two splits.** The dev split (60 items: 30 answerable, 20 that no policy covers, 10 probes of
  restricted policies) is the one thresholds are tuned on and changes are compared on. The test
  split (100 items) is held back: it is frozen before the one headline run that reads it, and
  nothing is tuned on it. [`evals/REGISTRY.md`](evals/REGISTRY.md) lists both with their hashes.
- **Running it.** `make eval` (`SPLIT=dev`, `MODE=replay` or `fake`) creates a database of its
  own on the local server, seeds it on the anchor date, asks every item as its asker and writes a
  report: retrieval (recall@5, MRR@10, nDCG@10), abstention, cited passages, key facts, access
  leaks and withheld sentences, each with a 95% interval. The report names the code tree, the
  split's hash, the models that served, where the recordings came from and the thresholds used.
  `make eval-record` records what replaying the dev split lacks, and resumes where a stopped run
  ended.
- **Numbers are dev baselines, kept in reports.** A baseline is recorded from the live models
  and committed under `evals/reports/`; this release has none yet, since its recordings come from
  the fake provider. This README quotes no number: a number in prose goes stale without notice,
  while a report says what produced it.
- **The fake provider measures nothing.** A run answered by the fake provider, or by recordings
  it made, checks that the pipeline works and says on its first line that it measures nothing
  about the models; its report is written to a temporary folder, outside the repository.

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
demo company and waits until everything is healthy. Then open http://localhost:3000/login and
pick a person:

| Person | Role | Sees |
|---|---|---|
| Priya Nair | employee | the directory, who is out and announcements, plus their own private details, job history, pay and payslips, attendance, leave, goals and reviews (this half's self review is in, waiting for their manager) |
| Arjun Mehta | manager | also the private details, job history, attendance, leave and goals of everyone below them (never their pay), an approvals inbox with three requests waiting, their own self review and their team's reviews to write (Priya's included), and the team's 9-box |
| Meera Iyer, Rohan Kulkarni | HR | everyone's records, pay and payslips and the audit log; can hire, transfer and record exits, manage leave types and adjust balances, decide when no manager can (a bank-account change is waiting), run payroll (a run one of them prepared, the other finalizes; the latest seeded run waits to be marked paid), run review cycles and post announcements |
| Kabir Shah | admin | what HR sees except pay, plus users and roles, failed jobs and the mock email outbox; payslips only through an audited break-glass read, and no part in payroll; can post announcements |

| URL | What |
|---|---|
| http://localhost:3000 | landing page |
| http://localhost:3000/app | the Command Center (after signing in) |
| http://localhost:3000/app/people | the directory; also `/app/people/mosaic`, `/app/org` and `/app/departments` |
| http://localhost:3000/app/attendance | clock in and out and your month at a glance; also `/app/attendance/team` |
| http://localhost:3000/app/leave | balances, applying with a live preview and your requests; also `/app/leave/calendar` |
| http://localhost:3000/app/approvals | the approvals inbox |
| http://localhost:3000/app/knowledge | the policy library; a policy's page with its viewer |
| http://localhost:3000/app/knowledge/ask | Ask policies; also `/app/knowledge/playground` for HR and admins |
| http://localhost:3000/app/admin/ai-usage | the AI usage card, for HR and admins |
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
| `make up-replay` / `make up-record` | the stack on the frozen clock's anchor date, answering model calls from the committed recordings, or recording the ones they lack (`LLM_RECORD_SOURCE=fake` or `live`) |
| `make cassettes SOURCE=fake` | record what every suite's recordings lack (the seed, the dev split, the browser tests, the memory probe), then tidy them; `SOURCE=live` needs the keys in `.env`; it deletes the local database |
| `make eval SPLIT=dev MODE=replay` | run the RAG eval suite in a database of its own and write its report (`MODE=fake` needs no recordings) |
| `make eval-record SOURCE=fake` | record what replaying the dev split lacks, resuming a stopped run |
| `make memory-probe` | the API under 512 MiB without swap: one policy upload, its ingestion and five answers, failing above 450 MiB |
| `make anchor-date` | print the frozen clock's anchor date |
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
| v0.3.0 | Time, leave and approvals |
| v0.4.0 | Payroll, performance and announcements |
| v0.5.0 | Recruiting, careers page and onboarding |
| **v0.6.0** | **LLM gateway and knowledge retrieval with citations** (this release) |
| v0.7.0 | Vera, the copilot, with human-in-the-loop approvals |
| v0.8.0 | AI-assisted recruiting and analytics |
| v0.9.0 | MCP server and guardrails |
| v0.10.0 | Quality, observability and resilience |
| v1.0.0 | Launch: live demo, polish and documentation |

The [changelog](CHANGELOG.md) records what each release added.

## Security
Please report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## License
Copyright (c) 2026 Utsav Jain. All rights reserved; see [LICENSE](LICENSE).

You may view this repository, and clone and run it privately to evaluate the author's work, for
example in a hiring process. Any other use, copying, modification, distribution or hosting, in
whole or in part, needs the author's prior written permission: open an issue titled
"Permission request", or contact the author through [GitHub](https://github.com/UtsavJain07).

Third-party components keep their own licences. Token counting ships the vocabulary of BAAI's
[bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) (MIT licence) as one hashed
digest per entry, in `backend/src/verve/ai/text/bge_vocab.hashes`.
