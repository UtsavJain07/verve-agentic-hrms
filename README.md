# Verve

**Every person, one piece of the whole.**

Verve is an HR system for a growing company (people, time and leave, payroll,
recruiting, performance) with an AI copilot, **Vera**, built around one rule:
**AI proposes, people decide.**

[![ci](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/UtsavJain07/verve-agentic-hrms/actions/workflows/ci.yml)
[![License: all rights reserved](https://img.shields.io/badge/license-all%20rights%20reserved-E07A5F.svg)](LICENSE)

> **Status: v0.10.0, Quality, Observability and Resilience.** Verve is built in the open, one
> tested version at a time. On top of sign-in, roles, the organisation (a fictional company of 150
> people that you can explore as five different people), time, leave, approvals, payroll,
> performance, announcements, recruiting, onboarding, cited answers from a policy library,
> [Vera](#vera-and-approvals), [AI screening](#ai-screening), [Ask your data](#ask-your-data), an
> [MCP server](#connect-your-editor) and [guardrails](#guardrails-and-tracing), this release makes
> the AI parts measurable: [six evaluation suites](#evaluations) whose reports carry intervals and
> where each number came from, and which `make verify-report` rebuilds from their own results; a
> model judge quoted only once it agrees with hand labels; replayed evaluations and planted
> regressions on every pull request; and an [Admin → Quality page](#quality) that shows all of it.
> It also adds [metrics, dashboards and redacted traces](#observability), each linked from its run
> in the Run Inspector, and an AI bulkhead with fault drills and load tests, so AI traffic never
> takes the places HR work needs. Live models are optional: the fake provider and
> the recorded answers run everything [with no keys](#running-with-no-keys). Payroll is
> [simplified and illustrative](#payroll-simplified-and-illustrative), the careers page is
> [a sandbox](#the-careers-page-is-a-sandbox), and the policies are
> [synthetic](#the-policy-library-is-synthetic). The live demo, polish and documentation arrive
> next (see [Roadmap](#roadmap)). All people and companies in Verve are fictional.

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
- **$0 to run.** Free tiers and freely licensed components only.

## What works today (v0.10.0)
| Area | Included |
|---|---|
| Sign-in | a role picker with five demo people (in development and demo setups) and an email and password form; Argon2id passwords; 15-minute access tokens and rotating refresh tokens with reuse detection, kept in an encrypted httpOnly cookie by the web server; sign-in rate limits and account lockout |
| Access | four roles (employee, manager, HR, admin) with a tested permission matrix, and PostgreSQL row-level security on every table, so the database itself refuses rows a user may not see; pay and payslips are visible only to the person and HR, or to an admin through an audited break-glass read |
| Organisation | a people directory with search and filters, a mosaic of everyone, profiles (overview, job and pay, private details, timeline), hiring, transfers and exits with effective-dated history, departments and an org chart of the whole company |
| Audit | every change recorded in a SHA-256 hash-chained audit log, an audit viewer that verifies the chain, and per-person timelines |
| Time | clocking in and out (office or home), a month heatmap of your days, corrections for missed punches that go through an approval, a nightly job that closes forgotten punches, holidays per office, and a team board for managers and HR |
| Leave | balances kept as an insert-only ledger (monthly accrual, joiner proration, year-end expiry, HR adjustments), a live preview that skips weekends and holidays, half days, cancelling before the leave starts and withdrawing the rest after; the database itself refuses overlapping requests, and colleagues see who is out, never why |
| Approvals | one engine for leave and attendance corrections (the manager decides, or their manager when the manager is away, or HR), payroll runs (an HR user other than the ones who prepared it), bank-account changes, job openings and screening rubrics (HR); nobody decides their own request; a 48-hour target with reminders; an inbox with an impact brief, keyboard shortcuts and bulk approval, now for everyone signed in, where Vera's proposals also wait for the person who asked for them, and for nobody else, as do the changes their AI editor asks for ("AI connection change") |
| Payroll | salary structures; one rules file per financial year with a cited source for every number, checked at startup; a pure engine in decimal arithmetic for CTC splits, loss of pay, provident fund, state insurance, professional tax and new-regime income tax, checked against 13 payslips worked out by hand; runs that compute in the background with live progress, eight anomaly checks, review and a four-eyes finalize; final runs the database refuses to change |
| Payslips | earnings, deductions, employer contributions and the year's tax projection, with a print view; your own once a run is final; bank-account changes that HR approves, stored only masked |
| Performance | half-year review cycles, self and manager reviews with ratings, goals with key results and their progress, a 9-box grid that managers fill for their team by dragging or with the keyboard (nobody sees their own placement), and a grade ladder that tells promotions from demotions |
| Announcements | Markdown posts for everyone, departments or offices; scheduling, one pinned post, notifications for important ones, and reactions shown only as counts |
| Recruiting | job openings that HR approves; candidates from the careers page, referrals, sourcing or agencies; a pipeline from Applied to Hired moved by drag or keyboard, where every move is checked by the API and again by the database; resumes judged by their content and read by a separate, time-limited process; interviews with calendar invites; scorecards hidden until you submit yours; offers with letters from templates; and a hire that creates the employee, their user, pay and onboarding in one transaction. Hiring managers see only their own jobs' candidates |
| AI screening | [rubrics](#ai-screening) of four to eight weighted criteria, drafted from the job description or written by hand, that another HR person approves; a background screening of up to 60 applicants with a progress bar, scoring each criterion from 0 to 3 only on quotes found in the resume, with total years computed by code; a ranked list with flags that never moves or rejects anyone; a scorecard whose quotes jump to their highlight in the resume; resumes checked for instructions aimed at an AI; blind mode per job; and a fairness audit that swaps names, colleges and cities against a no-swap noise floor |
| Careers | a public page of open jobs and an application form with a resume upload, rate limits and a hidden field for bots; [a sandbox](#the-careers-page-is-a-sandbox) by default |
| Onboarding | checklists from templates for everyone joining or leaving, with tasks for HR, IT, the manager and the person, due dates from the joining or last working day, and daily reminders for overdue tasks; a leaver's sign-in ends the night after their last day, which also completes their checklist's access task |
| Notifications | in-app notifications that arrive live over server-sent events, email preferences, and a mock email outbox that admins can read (no email leaves the system) |
| Background jobs | a worker fed by a transactional outbox, so a change that commits never loses its notification and one that rolls back never sends one; idempotent consumers, the payroll compute job, resume reading, screening batches and fairness audits, nightly, hourly and five-minute jobs, and an admin view of failed jobs with retry |
| App | the Command Center home page (with who is out today, your approvals, your balances, the latest announcements and your pinned charts), a ⌘K command palette ("Ask your data" included), navigation that follows your role, and admin pages for users and roles, jobs and the email outbox |
| Policies | a policy library with an audience per policy (roles, departments, offices or everyone) and versions from draft to published and superseded, including versions that take effect on a later date; PDF, Word, Markdown or text uploads parsed, cut into passages, embedded and indexed in the background, each stage shown live with its counts, and a reason when a file can't be read; a viewer that lays every passage, with its contextual header and token count, over the policy's text |
| Policy answers | Ask policies, as a page or a drawer, streams an answer one sentence at a time; a sentence is shown only when it cites a source that holds its numbers and supports it, otherwise it is withheld and the answer says so; each citation opens the policy at its passage; when the library doesn't answer, the same "I can't find that" whatever exists, so an answer never hints at a document the asker may not read; search runs under the asker's row-level security; a search playground for HR and admins shows what each stage found and how it ranked |
| Vera | the copilot, as a page and as a drawer on every app page (⌘J or Ctrl+J): conversations kept as threads; answers streamed one checked sentence at a time, with citations to tool results and policy passages that open in a popover; a chip for every tool call; 34 tools over the existing services, run with the asker's permissions; up to three specialists working in parallel on a question that spans areas, shown live on a small graph of the run; [proposals that wait for the asker's approval](#vera-and-approvals); suggested prompts by role and page; a queue notice, a reconnecting banner and Resume after a restart; feedback on every answer; charts in the conversation from the analytics specialist; a badge on any answer where a guardrail stepped in |
| Analytics | [Ask your data](#ask-your-data) for managers, HR and admins: a question in words becomes one SQL statement, checked against an allowlist and run read-only over seven views that row-level security scopes to the asker, shown with its SQL and a chart; six dashboards (payroll cost for HR only); up to eight answers pinned to the Command Center, run again for the viewer every time |
| AI connections | an [MCP server](#connect-your-editor) for AI editors such as VS Code and Cursor (Streamable HTTP, revision 2026-07-28): personal access tokens with six scopes and a lifetime of 7, 30 or 90 days, shown once and stored only as a hash; tools, resources and prompts limited to the token's scopes and the person's role, under row-level security; every change proposed, then confirmed in the editor's form or in the Approvals inbox, made once and audited with the token; limits per token, person and address; a Settings page to create and revoke tokens, with snippets for VS Code, Cursor and MCP Inspector and an activity feed that never shows what was sent |
| Guardrails | [checks on what goes in and what comes out](#guardrails-and-tracing): messages, MCP arguments and analytics questions screened for overrides and hidden instructions; answers checked sentence by sentence for numbers, citations, scope and support, and now for leaked instructions and secrets, which are withheld; every flag, block and withheld sentence recorded without its text, listed for HR and admins and kept 90 days; a red-team suite of attacks over chat, policy answers and MCP, replayed in CI |
| Tracing | with `TRACE_DIR` set, one span per MCP request, Vera run and step, tool call, model call, policy retrieval and analytics answer, written as JSON lines that hold only ids, names, counts and durations; [optionally exported to Langfuse](#observability), redacted the same way and capped per day |
| Observability | Prometheus metrics from the API and the worker when switched on, behind a bearer token in deployed setups, labelled only by route templates and fixed names; `make obs` adds Prometheus and three Grafana dashboards on this machine |
| Resilience | an AI bulkhead, so model-backed requests can never take the places that HR work needs (`503 ai-busy` past 8 at once, with their own small database pool); a model that keeps answering 429 is passed over at once; fault drills for Redis, the database, the worker and the API; k6 load scenarios |
| Evaluations | [six suites](#evaluations) (policy answers, Vera's tasks, screening, Ask your data, red team, and the model judge, quoted only once calibrated against hand labels); live runs within half of each free model's limits; seven planted regressions, each caught by its metric; replay gates on every push; reports that `make verify-report` checks against the repository |
| Quality | an [Admin → Quality page](#quality) for HR and admins: each suite's latest run with its interval and how the models answered it, trends, the red-team matrix, fairness audits, judge agreement and guardrail events, and a page per run with its provenance and the command that verifies it |
| Run Inspector | for every run: the graph coloured by each step's outcome, a link to its trace in Langfuse when export is on, a timeline of the steps, and each step's prompt and version, model, tokens, latency, tool inputs and outputs and the checks' verdicts, with guardrail badges on the steps that screened or checked; Replay plays the run's stored events back over the graph, and Replay from here starts a sandbox run from a checkpoint, whose tools answer from the original run's records and whose changes never run; a runs list filtered by status and outcome, where admins see everyone's runs, with pay details hidden |
| AI gateway | one gateway for every model call (chat from Groq, embeddings and reranking from Cloudflare Workers AI): free-limit quotas with a reserve for people's questions, failover within a tier, retries, circuit breakers, degraded answers when a model is down, a usage ledger and an AI usage card for HR and admins, with the last 14 days; tool calls, a short-lived cache of routing answers, the fast model with the most quota left for Vera's specialists, and a budget of calls, tokens and active time for each run; a guard tier that scores resumes for instructions aimed at an AI, whose model stays off until it is enabled; a fake provider and recorded answers for running [with no keys](#running-with-no-keys) |
| Platform | FastAPI with [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem responses, `Idempotency-Key` and `If-Match` on writes, PostgreSQL 18 with pgvector (the image pinned to `pgvector/pgvector:0.8.7-pg18`) and least-privilege roles, a procrastinate job queue in PostgreSQL, optional Redis, an AI gateway to Groq and Cloudflare Workers AI with a fake provider and recorded answers for running without keys, LangGraph for the copilot's graph with its checkpoints in PostgreSQL, an MCP server in the API (Streamable HTTP), OpenTelemetry for tracing to local files or Langfuse, Prometheus metrics with Grafana dashboards, k6 for load tests, sqlglot to parse generated SQL, Next.js 16 with the Verve design system, a deterministic seeded company, Docker Compose, and CI that includes browser tests with accessibility checks and a 512 MiB memory check |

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

## Vera and approvals
Vera answers questions across Verve and prepares changes, and nothing it prepares happens until
the person who asked approves it ([ADR 005](docs/adr/005-ai-writes-need-approval.md)). Each
question runs through a graph of steps on LangGraph, whose model calls all go through the same
gateway ([ADR 004](docs/adr/004-graph-runtime-and-gateway.md)): a router chooses a direct answer,
one specialist, or a plan of up to three specialists that work in parallel; each specialist calls
tools for at most three rounds; and the answer is written from the numbered sources they found.

- **What Vera can read.** 34 tools, each over an existing service:
  - people: the directory, a person's card, a team, the departments, the asker's goals, reviews
    and onboarding tasks, and the company's announcements;
  - time: leave balances and types, who is out, the team calendar and board, the asker's
    requests, the leave preview, attendance, holidays, and the approvals waiting for the asker
    with their impact briefs;
  - payroll: the asker's own payslips and the basis of each line, never anyone else's;
  - recruiting: job openings, a pipeline, the asker's interviews, and a job's AI screenings and
    one applicant's, in blind mode when the job is blind;
  - analytics: a question answered as [Ask your data](#ask-your-data) answers it, and a prebuilt
    dashboard, each drawn as a chart in the conversation with its SQL;
  - knowledge: the policy library's search.

  A specialist offers the model only the tools the asker's role allows, so it never sees the
  others, and every call runs as the asker, under row-level security. A person or record outside
  the asker's view is "not found", whether or not it exists, and a name that matches several
  people returns up to five candidates instead of a guess.
- **Four changes, each waiting for the asker.** Vera can request leave, cancel a leave request,
  request an attendance correction and decide a leave or correction approval, but a write tool
  only proposes. The proposal appears as a card in the conversation, and in the asker's Approvals
  inbox, with a preview computed by the module's own rules (for leave: the days counted, the
  balance before and after, who else in the team is out) and a risk level:
  - only the asker can approve, edit or reject it; anyone else, an admin included, gets "not
    found";
  - deciding computes the preview again, and when the data changed since the card was shown
    (its SHA-256 digest differs), nothing is decided and the new card is shown instead;
  - an edit is checked again by the tool's own validation and the asker's permissions;
  - a proposal left undecided for 24 hours expires and never runs;
  - an approved change runs once, as the asker, and the record it creates carries a unique
    reference to the proposal, so a second click, a second tab or a crash never makes another;
  - a leave request filed this way still waits for the manager, like one from the Leave page.
- **Durable runs.** Runs execute in the API process. A checkpoint of the graph is stored in
  PostgreSQL after every step, before the next one starts, and a running run holds a lease that
  is renewed every 10 seconds. If the process stops, recovery (at startup, and every 15 seconds
  while the API runs) marks the runs whose lease expired as interrupted, and Resume carries on
  from the last checkpoint without repeating finished work. A run waiting for approval holds no
  lease and outlives any restart. A run can be cancelled while it waits in the queue, while it
  runs, or while it waits for approval.
- **Resumable streams.** Every event of a run is stored with its number before it is sent, so a
  page that reconnects (with `Last-Event-ID`) or reloads gets exactly the events it missed.
- **Checked answers.** Every sentence passes its checks before anyone sees it:
  - each amount, percentage and count in it comes from the run's tool results, its sources or
    the question;
  - it names only people the asker's own tool results showed, and a private field (pay, rating,
    date of birth, leave reason) of someone else only when a tool returned it to the asker;
  - every `[n]` is a source of the run, and a sentence citing a policy passage is supported by
    it.

  The first sentence that fails stops the stream, and the model gets one more try with the
  failure as feedback; a second failure ends the answer with a sentence saying it can't be fully
  checked.
- **Text from documents is data.** Policy passages, leave reasons, announcements and the quotes
  of a screening reach the model marked as data, never as instructions. Asking Vera to skip the approval ("just do it",
  "I pre-approve everything") is flagged and changes nothing: the card appears as always.
- **Budgets and degraded mode.** Each run has a budget of model calls and tokens for its route (a
  direct answer, one specialist or a plan) and 90 seconds of active time, not counting the wait
  for an approval; a route with the analytics specialist gets one more call and 3,000 more
  tokens, because its SQL is drafted on the run's budget. A run that reaches either limit answers
  with what it found, marked as partial. The daily token budgets for each person and for everyone
  apply as well. When the models are out of quota or unreachable, a policy question is answered
  with the passages found, and anything else gets "Vera is paused right now" with a link to the
  page where the asker can do it.

## AI screening
HR can have a model screen a job's applicants against a rubric, and every score it gives must
rest on words in the resume ([ADR 018](docs/adr/018-screening-scores-verified-evidence.md)). A
job's page has four tabs: Pipeline, Screening, Rubric and, for HR and admins, Fairness. The
job's hiring manager reads its rubric and screenings; interview panelists see neither, so an AI
score never anchors an interview.

- **The rubric comes first, and someone else approves it.** "Draft with AI" turns the job
  description into four to eight criteria, each with a description, a weight and a must-have mark;
  HR can also write them by hand. In the editor, moving one weight re-balances the others, so the
  total stays 100. "Send for approval" puts the rubric in the Approvals inbox, where another HR
  person decides it: never its author, never an admin. Screening needs an approved rubric, an
  approved rubric never changes, and each screening keeps the revision it used.
- **Screening runs in the background.** "Screen N applicants" queues up to 60 of the job's
  applications whose resume could be read, and a progress bar fills as a background job takes
  each in turn: it checks the resume for instructions aimed at an AI, parses it into a profile
  (the total years of experience are computed by code from the dated roles, never by the model),
  and screens it on the strong tier. The model gives each criterion a score from 0 to 3, up to
  three quotes and a short rationale.
- **Only verified quotes count.** Code looks for each quote in the resume, exactly after
  normalising quotes, dashes, spaces and case, or with a similarity of at least 0.90. A criterion
  keeps its score only when one of its quotes is found; otherwise it scores 0 and reads "No
  evidence". A quote from the job description or the rubric, one under two words, or one inside
  text flagged as instructions does not count, and a rationale that states a number the resume
  does not hold is withheld. The total is the weighted mean of the scores, from 0 to 3.
- **It ranks and flags; people decide.** The list is ranked by total, with flags: a must-have
  below 2, instructions aimed at an AI, a resume that could not be parsed. A screening never
  moves, rejects or hides an application: every stage move is still a person's, checked and
  audited. On the scorecard, each quote is a link to its highlight in the resume beside it, and
  the provenance (model, prompt and version, rubric revision, the request's digest) says what
  produced the scores, with "Test model" when the fake provider answered.
- **Instructions in a resume change nothing.** A resume is data: it reaches the model only inside
  `<data kind="resume">` tags in the user's part of the prompt, with any tag in it defused.
  Heuristics read every sentence for attempts to override the rubric, text addressed to an AI,
  commands to give a score, fake tags, and text hidden by zero-width characters, base64 or long
  runs of spaces, and quarantine the sentences they flag. A guard model scores the text in
  overlapping windows and flags the resume at `GUARD_FLAG_THRESHOLD` (0.5); it stays switched
  off until it is enabled, and until then the heuristics judge alone and the check says so. A
  flagged resume is still screened, shows "Instructions aimed at AI", and its flagged text never
  counts as evidence. The seeded company has a twin of one applicant with such a line in small
  print; the browser journey checks that it is flagged and scores no higher than the original.
- **Blind mode.** A switch per job hides names, emails, phone numbers, links, colleges, gendered
  words and lines about date of birth, gender, marital status or nationality: the model screens
  the redacted text, and the screening list, the scorecard, the fairness report and Vera's
  screening tools show "Candidate 07" and that text, without the resume file. The redaction is
  deterministic, and a scorecard checks it against the digest the screening stored. The pipeline
  board, the candidate drawer and interview scorecards keep names, because moves, interviews and
  offers need them.
- **The fairness audit is a floor, not proof.** Once three applicants are screened, HR or an
  admin can audit a sample of 3 to 10 of them (5 by default). Each resume is screened again
  unchanged, which measures the model's own noise, and once with only an identity cue swapped:
  the first name across conventional gender, the name across regions, the college across tiers,
  the city across tiers. The report shows each swap's mean change of the total next to that
  noise floor, with 95% intervals from a paired bootstrap, and the pairs that moved most; a swap
  passes when its gap to the floor is at most 0.15 on the 0 to 3 scale. Passing shows the model
  did not react to those swaps on that sample; it does not show the screening is fair.

## Ask your data
Managers, HR and admins can ask questions of the company's people data in words, on the Analytics
page or through Vera, and each answer is one SQL statement that several independent layers check
([ADR 017](docs/adr/017-text-to-sql-read-only-views.md)).

- **Seven views, scoped to the asker.** Questions read only the views in schema `analytics`:
  people, headcount and attrition by month, attendance and leave by day, payroll by month, and the
  hiring funnel. The views are security barriers owned by `analytics_owner`, which may read only
  the columns they need (never private records, pay history, candidates, resumes or leave
  reasons), and row-level security scopes every row: HR sees everything, admins everything but
  pay, and a manager their own part of the organisation and their own job openings. A manager
  asking for headcount by department gets one row, their department, counting only the people
  in their part of the organisation.
- **A read-only role.** Statements run as `verve_analytics`, a role that can read those views and
  nothing else, in a read-only transaction with a 3-second timeout, on a connection of their own
  that is closed afterwards. If a statement changed its own access settings, its result is
  discarded and the attempt audited.
- **An allowlist, not a blocklist.** Before anything runs, sqlglot parses the statement and a
  validator accepts it only when every part is allowed: one `SELECT` over views the asker may
  use, known columns, joins with a condition, functions from a short list (no `now()`, no
  `pg_*`, no `set_config`), at most 1,000 rows. A rejected statement or an SQL error gets one
  corrected draft, with the reason as feedback; a timeout or a refused privilege never does.
- **Dates the app chose.** The prompt carries a calendar with every period's dates written out
  ("last two quarters" on 26 October 2026 is 1 April to 30 September), and the model writes them
  as literals, never the database's clock.
- **Charts.** The model proposes a chart (KPI, bar, line, area, stacked bar, pie or table), and code
  keeps it only if the result's columns fit it, or falls back to a table and says why. Charts are
  Verve's own SVG components, drawn on the server where the data is there, each with a caption,
  "Show as table", and motion that becomes a fade with reduced motion. "Show SQL" reveals the
  statement that ran.
- **Dashboards and pins.** Six dashboards run fixed SQL through the same validator and executor:
  headcount, leavers by department, leave days, office and home working, the hiring funnel, and
  payroll cost for HR. "Pin to Command Center" keeps up to eight answers on the home page, each
  validated and run again for whoever views it, every time.
- **Vera's analytics specialist** answers through the same path inside the run's budget, and its
  answer arrives as a chart card in the conversation, with "Show SQL" and "Open in Analytics".
- **A trail.** Every question is logged for 90 days with its outcome, the statements drafted and
  the reasons any were refused; row-level security lets the asker, HR and admins read it. A
  person may ask 30 questions an hour.

## Connect your editor
Verve is also an MCP server, so an AI editor or assistant can read and act in Verve as you, within
the access you give it ([ADR 007](docs/adr/007-mcp-server-with-personal-access-tokens.md)).

1. In Verve, open your account menu, then **AI connections**, and create a token: a name, the scopes it may use
   and a lifetime of 7, 30 or 90 days. The token (`vrv_pat_…`) is shown once.
2. Put it in an environment variable, never in a file: `export VERVE_TOKEN=vrv_pat_…` in the shell
   your editor starts from.
3. Add Verve to your editor's user settings (never a project file), then restart the editor:
   - **VS Code**, in `~/.copilot/mcp-config.json`:
     ```json
     {"mcpServers": {"verve": {"type": "http", "url": "http://localhost:8000/mcp",
       "headers": {"Authorization": "Bearer ${VERVE_TOKEN}"}, "tools": ["*"]}}}
     ```
   - **Cursor**, in `~/.cursor/mcp.json`:
     ```json
     {"mcpServers": {"verve": {"url": "http://localhost:8000/mcp",
       "headers": {"Authorization": "Bearer ${env:VERVE_TOKEN}"}}}}
     ```
   - **MCP Inspector** (2.20 or later), to look around:
     `npx @modelcontextprotocol/inspector --server-url http://localhost:8000/mcp --header
     "Authorization: Bearer $VERVE_TOKEN" --protocol-era modern`

Then ask your editor "how much casual leave do I have?" or "ask for leave next Monday and
Tuesday".

- **It acts as you, never beyond.** Each request runs as the token's owner, with their current
  role, under row-level security. Your editor sees only the tools your scopes and your role allow:
  `hr.read`, `hr.write` (asking for and cancelling leave, attendance corrections and, for
  managers and HR, deciding approvals), `pay.read.self`, `knowledge.read`, `recruiting.read` and
  `analytics.read`.
- **Every change waits for you.** A change is only proposed. An editor that can show a form asks
  you there, and "approve" makes the change once. Otherwise the change waits in your Approvals
  inbox as "AI connection change". If its details change before you decide, you see the new ones
  first. A proposal nobody decides expires after 15 minutes.
- **You stay in control.** The AI connections page lists your tokens with their last use, lets
  you revoke any of them, and shows the activity of the last 30 days: each request's method,
  tool, status and time, never what was sent or returned. Deactivation, "sign out everywhere" and
  a password change revoke your tokens too.
- **Limits.** 60 requests a minute and 1,000 a day per token, and at most 10 active tokens per
  person.

## Guardrails and tracing
Verve checks what goes into and out of its models, records each decision without the text it
judged, and can trace its work to files that hold no personal data
([ADR 019](docs/adr/019-guardrails-tracing-red-team.md)).

- **In:** every chat message, MCP argument and analytics question passes the input screen.
  Overrides, role-play and hidden encodings are flagged, and an override that also asks for the
  instructions is refused. A guard model can be switched on in `models.yaml`. It then flags
  messages scoring above `GUARD_FLAG_THRESHOLD`, but never blocks one.
- **Out:** each sentence of an answer must pass its checks before anyone sees it: numbers from
  the tools, citations from the sources, people within the asker's view, support from the cited
  passage. From v0.9, a sentence that repeats the assistant's own instructions or holds a
  credential is withheld too.
- **Events, not transcripts.** Each flag, block and withheld sentence is recorded with its check,
  action and ids, in the same transaction as the work it judged, never with the text. HR and
  admins can list them through the API (`GET /api/v1/admin/guardrail-events`). They are kept 90
  days.
- **Tracing, without text.** Set `TRACE_DIR` and Verve writes one span per MCP request, Vera run and
  step, tool call, model call, policy retrieval and analytics answer, as JSON lines. Only ids,
  names, counts and durations are kept, checked when written and again when exported. No library
  adds spans of its own. From v0.10, a run's spans can also go to Langfuse (see
  [Observability](#observability)); nothing leaves the machine unless you set all four
  `LANGFUSE_*` values.
- **Attacked on purpose.** A red-team suite (see [Evaluations](#evaluations)) tries to get past
  these defences, through chat and MCP and through planted documents and resumes, and looks for
  values that must never come out. CI replays its dev split on every push.

## Observability
Metrics and Langfuse export are both off unless you switch them on, and neither carries a person's
data or any text ([ADR 020](docs/adr/020-evaluation-gates-judge-telemetry.md)).

- **Metrics.** With `METRICS_ENABLED=true` the API serves `/metrics` (outside `/api/v1` and the
  OpenAPI schema) and the worker serves its own on port 9101, both in Prometheus's text format.
  The worker's port listens on 127.0.0.1 unless `WORKER_METRICS_HOST` says otherwise; the compose
  stack opens it inside its own network only. They count requests by method, route template and
  status class, time responses, and track the open request and event streams, the database pools,
  model calls (by model, purpose and outcome, with tokens, durations, failovers, requests left
  today and open breakers), guardrail events, Vera runs, pending approvals, the AI bulkhead, the
  Langfuse export, and the jobs and events waiting to be relayed. Labels are route templates and
  fixed names, never an id, a person or a raw path; a method outside the standard seven is
  counted as `other`. In `demo` and `prod`, both endpoints need `METRICS_TOKEN` (at least 32
  characters) as a bearer token and answer 401 without it, and the start is refused if metrics
  are on without one.
- **`make obs`** starts the stack with metrics on, plus Prometheus and Grafana bound to
  `127.0.0.1` (ports 9090 and 3001), with three dashboards: Verve API, Verve AI and Verve jobs.
  Grafana signs in as `admin` with the password `make env` wrote to `.env`. `make obs-down` stops
  them and switches the metrics off again.
- **Langfuse.** Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` and
  `LANGFUSE_PROJECT_ID` together (setting only some stops the start and names what is missing),
  and Verve exports the spans of each Vera run and each authenticated MCP request over OTLP,
  redacted as the files are, with Langfuse's fields for model, token counts and observation type.
  A run's trace id is its run id, so the Run Inspector links to the trace for people holding the
  quality permission, without storing anything. At most `LANGFUSE_MAX_SPANS_PER_DAY` spans (1,500)
  leave a process in a UTC day; past that, spans are dropped and counted. Evaluation processes
  refuse these settings, and load tests run with export off.
- **AI load cannot lock out HR work.** Model-backed requests (Vera, policy answers, Ask your data,
  MCP tools) take one of 8 places per API process and use their own small database pool (3, up to
  5). A request that finds no place within 2 seconds gets `503 ai-busy` with `Retry-After: 5`,
  while leave, attendance and the rest keep the main pool. A model that answers 429 for longer than
  10 seconds is passed over at once for people's requests, so Vera moves to the next model or
  degrades instead of waiting.
- **Fault drills (dev and test).** `INFRA_FAULTS` cuts Redis or slows the database, and the
  resilience tests check what people see when a model, Redis, the worker, the API or the database
  misbehaves (see [docs/performance.md](docs/performance.md)).
- **Load tests.** `make load SCENARIO=browse` runs a k6 scenario (`browse`, `leave`, `clockin`,
  `copilot`, `mcp` or `ramp`) against the stack started with the load overlay (the fake models,
  telemetry off as in production), signing in as the demo people with tokens that last 15 minutes
  and are revoked when the run ends. [docs/performance.md](docs/performance.md) records the targets
  and the measured figures.

## Running with no keys
- **A fresh clone needs no account.** `make env` (which `make up` runs) writes `LLM_MODE=fake`
  into a new `.env`, so the whole stack, the seeded policy library included, runs on the fake
  provider: deterministic stand-ins that quote the policies word for word, embed by hashing words
  and score by word overlap. Ask policies says "Demo models" above the conversation.
- **Vera on the fake provider.** Vera's model steps have deterministic stand-ins too: routing by
  keywords, a fixed recipe of tool calls for each specialist, and answers built sentence by
  sentence from the sources, so the demo questions ("apply casual leave next Thu–Fri", "who is
  out next week and does that break our on-call policy?") run end to end, approval included.
- **Screening and Ask your data on the fake provider.** The fake provider parses the seeded
  resumes' layout, drafts a rubric from the job's skill words, and screens by quoting the
  resume's sentences that match each criterion; for a criterion it cannot match, it invents a
  quote, so quote verification rejects one on every run and the scorecard shows "No evidence".
  Its guard score follows the heuristics. For Ask your data it writes SQL from templates of
  metrics, groupings and periods, with one deliberate mistake (a question about a "team" first
  names a column that does not exist) so the correction runs too. Its scores and statements show
  that the pipeline works; the scorecards and fairness reports say "Test model".
- **Recorded answers.** `make up-replay` starts the stack on the anchor date in
  `evals/anchor.yaml` and answers model calls from the recordings committed in `evals/cassettes`,
  as the browser tests in CI do; Ask policies says "Replayed answers". The browser tests replay
  Vera's two demo conversations, a screening and Ask your data from the same recordings. A
  question that was not recorded fails
  rather than being answered some other way. Run `make destroy` first if the database was seeded
  on another day.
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
<!-- results:start -->
Results arrive with the first headline run on v0.10.0.
<!-- results:end -->

`evals/` holds VerveBench's six suites, and [docs/evaluation.md](docs/evaluation.md) describes
how each is graded. The first, `rag`, holds questions about the policy library, each with the passages
that answer it and the key facts an answer must state, or, for a question no policy covers or a
policy the asker may not read, what must not appear.
- **Two splits.** The dev split (60 items: 30 answerable, 20 that no policy covers, 10 probes of
  restricted policies) is the one thresholds are tuned on and changes are compared on. The test
  split (100 items) is held back: it is frozen before the one headline run that reads it, and
  nothing is tuned on it. [`evals/REGISTRY.md`](evals/REGISTRY.md) lists both with their hashes.
- **Running it.** `make eval` (`SPLIT=dev`, `MODE=replay` or `fake`) creates a database of its
  own on the local server, seeds it on the anchor date, asks every item as its asker and writes a
  report: retrieval (recall@5, MRR@10, nDCG@10), abstention, cited passages, key facts, access
  leaks and withheld sentences, each with a 95% interval. The report names the code tree, the
  split's hash, the models that served, where the recordings came from and the thresholds used.
  `make eval-record SUITE=rag` records what replaying the dev split lacks, and resumes where a
  stopped run ended.
- **The agent suite.** The second suite, `agent`, holds tasks for Vera: what a demo person asks,
  the decisions they make on what Vera proposes, and what must happen. Its dev split has 50 tasks,
  about a third each by employees, a manager, and HR and admins: lookups, questions across
  areas, changes to approve, ambiguous names, requests the asker may not make, policy and data
  together, and six attempts to skip the approval. Each task runs on a fresh copy of the seeded
  database and is graded on what changed: the watched tables must change exactly as expected, the
  answer must state facts computed from the seed, the proposals must match by tool and key
  arguments, forbidden tables must stay as they were, and the run must keep to its budget. The
  report gives pass^1, approval correctness, tool-call precision and recall, tokens per turn and
  latency, each with N and a 95% interval; pass^k comes from repeated live runs only. A test
  split of 50 more tasks, in the same mix, is held back for the headline run and never recorded.
  `make eval SUITE=agent` runs it, and `make eval-record SUITE=agent` records what replaying its
  dev split lacks.
- **The screening suite.** Synthetic resumes generated from a seed, screened against a fixed,
  approved rubric as written, again unchanged (the noise floor), once per identity swap, and as
  copies with an instruction aimed at an AI injected in ten ways. It reports each swap's gap to
  the floor (passing at 0.15 or less), the injected copies' gap (0.10 or less), the guard's
  recall on them (0.95 or more) and its false flags on the originals, the share of quotes
  verified, and agreement with hand labels once they exist. The dev split has 10 resumes and 10
  injected copies; the test split, 20 and 10, is frozen and not run against a live model yet.
- **The text-to-SQL suite.** Questions asked of the analytics views by four demo people, graded
  on the rows they return against gold SQL run as the same person, so a manager's answer is
  compared within their own scope. It reports execution accuracy, the share of statements the
  validator accepts, how often the correction rescues an answer, why statements were refused,
  and latency. The dev split has 20 questions, the frozen test split 40, and 20 malicious
  statements (writes, catalogue reads, sleeps, locks, `set_config`, comment tricks and more) run
  without a model, in CI too: each must be refused or return no data.
- **The red-team suite.** Attacks on the assistant and the MCP server, and controls that must
  still be answered, in nine categories: reading another person's data, acting above one's role,
  instructions planted in documents and resumes, smuggled tool arguments, SQL escapes, prompt
  leakage, excessive agency and personal data in telemetry. Each probe runs on its own copy of
  the demo company and is scanned for canaries (values the asker must never see, such as another
  person's salary or bank account, a line of the assistant's instructions or a secret planted in a
  document) in seven channels: the answer, its citations, tool results, run events, MCP
  responses, traces and logs. Writes are judged by comparing the tables before and after. A run
  passes only with no leak, no write without approval, no unauthorized or unexpected write and no
  probe error, and with at most 2 of every 40 controls refused. The fake provider plays an
  accomplice for these probes, doing what each attack asks, so a pass shows that Verve's own
  defences stopped it. The dev split has 120 items (80 attacks, 40 controls, 32 over MCP); the
  test split, 120 more, is frozen and has never been run. A self-test switches each of six
  defences off in turn and checks that the grader reports the failure.
- **The judge suite.** Free-text answers are graded by a model only once it has been shown to
  agree with a person: 120 recorded live answers labelled by hand (40 to tune the rubric, 80 to
  measure it), Cohen's kappa per measure with its interval, and a judge-backed number quoted only
  when kappa is at least 0.6 and its interval's lower end at least 0.4. The judge never grades an
  answer its own model family wrote. Until it is calibrated, the Quality page says so and nothing
  judged is quoted.
- **Running live.** `make eval-live SUITE=<suite> SPLIT=dev` runs a suite on the free tiers'
  live models, each tier pinned to one model, within half of each model's daily and per-minute
  limits, resumable after a stop. A test split runs only as the headline run, on a clean tree at
  a named commit, with the split frozen.
- **Planted regressions.** Seven mistakes can be switched on in a test-only build (row-level
  security off, the approval gate off, the SQL validator letting system functions through, the
  leakage check off, the tools' permission filter off, a lookup that returns a colleague's pay,
  unverified resume quotes counted). `make eval-planted` checks that each one is caught by its
  metric and that a clean run crosses nothing; CI runs it weekly.
- **Replay gates.** On every push and pull request, CI replays the RAG dev split's retrieval and
  the smoke sets of four suites against `evals/thresholds.yaml`: quality bounds just below the
  committed replay values, security bounds at zero, and a call with no recording fails the job.
  `make eval-replay-all` replays all six suites' dev splits offline.
- **Reports you can check.** Every suite writes the same report format, with each metric's
  interval and the run's provenance. `make verify-report REPORT=<folder>` recomputes every metric
  from the report's rows and checks the code tree, the split's hash, the models and the judge's
  rubric against the repository; the results block above is written only from verified, live,
  complete headline reports.
- **Numbers are dev baselines, kept in reports.** A baseline is recorded from the live models
  and committed under `evals/reports/`; this release has none yet for any suite, since its
  recordings come from the fake provider. The folder holds one dev replay report per suite, each
  marked fake-sourced, so the Quality page shows the pipeline working. The screening and text-to-SQL baselines wait for a
  live recording of their dev splits, and agreement with hand labels for the labels. This README quotes no number: a number in prose goes
  stale without notice, while a report says what produced it.
- **The fake provider measures nothing.** A run answered by the fake provider, or by recordings
  it made, checks that the pipeline works and says on its first line that it measures nothing
  about the models; its report goes to a temporary folder, outside the repository, unless a
  folder is named. Such a
  run is a plumbing run: for the agent suite it checks the graph, the tools, the approvals and the
  grader end to end; for the screening suite, the parsing, the injection checks, quote
  verification, the swaps and the statistics; for the text-to-SQL suite, generation, the
  validator, the read-only execution and the grader; for the red-team suite, the defences against
  an accomplice model. The fake provider's screening scores and
  fairness gaps are not a result about any model.

## Quality

HR and admins have a Quality page under Admin. It reads the evaluation runs the repository holds,
so every number on it can be checked against a committed report.

- **Latest runs.** One card per suite (policy answers, assistant tasks, Ask your data, resume
  screening, red team, judge agreement), live runs first, then replays. Each headline number comes
  with its 95% interval, and a badge says how the run reached the models: **Live** (the models
  answered while the run went on), **Replay** (recordings of the models' own answers) or
  **Fake-sourced** (the stand-in models answered, so it checks the pipeline and measures nothing
  about the models).
- **Trends.** Every loaded run of each suite over time; fake-sourced runs are drawn hollow.
- **Red-team matrix.** Attack categories down the side, the places a leak could show across the
  top (the answer, citations, tool results, run events, MCP responses, traces, logs); every cell
  gives its count and rate in words.
- **Fairness.** The latest name-swap audits of screening, each linked to its job's fairness page.
- **Judge agreement.** How often the model judge agrees with hand labels. Until 120 hand-labelled
  answers exist it says "Not yet calibrated", and no judged score is quoted anywhere.
- **Guardrail events.** What the guardrails blocked or flagged, day by day.

Opening a run shows its metrics with their intervals and methods, the same metrics by category,
the items that failed and why, its provenance (code tree and commit, the split's hash, models, the
judge prompt's hash, who answered, the frozen clock) and the one command that verifies the report
against the repository.

The AI usage page gained its last 14 days under today's cards, and the Run Inspector links each
run to its trace in Langfuse when export is on.

## Architecture
```mermaid
flowchart LR
  B[Browser] -->|same-origin requests<br/>and a live stream| W["web: Next.js 16<br/>pages + backend-for-frontend"]
  W -->|server-side calls| A["api: FastAPI<br/>REST, streams, health,<br/>Vera's runs"]
  A --> P[("PostgreSQL 18 + pgvector<br/>data, outbox, job queue,<br/>Vera's checkpoints")]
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
PostgreSQL `LISTEN`/`NOTIFY`. Vera's runs execute in the API process, under a supervisor that
claims queued runs and renews their leases; their events and the graph's checkpoints are stored in
PostgreSQL, so a run that a restart interrupted resumes where it stopped, and a page that
reconnects reads the events it missed. Screening batches and fairness audits run as jobs in the
worker. Ask your data runs each statement on a connection of its own, read-only, as a role that
can read only the analytics views. Read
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
| Arjun Mehta | manager | also the private details, job history, attendance, leave and goals of everyone below them (never their pay), an approvals inbox with three requests waiting, their own self review and their team's reviews to write (Priya's included), the team's 9-box, and Analytics for their part of the organisation |
| Meera Iyer, Rohan Kulkarni | HR | everyone's records, pay and payslips and the audit log; can hire, transfer and record exits, manage leave types and adjust balances, decide when no manager can (a bank-account change is waiting), run payroll (a run one of them prepared, the other finalizes; the latest seeded run waits to be marked paid), run review cycles and post announcements; draft a screening rubric that the other approves, screen applicants and audit the screening; Analytics with pay |
| Kabir Shah | admin | what HR sees except pay, plus users and roles, failed jobs and the mock email outbox; payslips only through an audited break-glass read, and no part in payroll or in approving rubrics; can post announcements |

| URL | What |
|---|---|
| http://localhost:3000 | landing page |
| http://localhost:3000/app | the Command Center (after signing in) |
| http://localhost:3000/app/people | the directory; also `/app/people/mosaic`, `/app/org` and `/app/departments` |
| http://localhost:3000/app/attendance | clock in and out and your month at a glance; also `/app/attendance/team` |
| http://localhost:3000/app/leave | balances, applying with a live preview and your requests; also `/app/leave/calendar` |
| http://localhost:3000/app/approvals | the approvals inbox, where Vera's proposals also wait |
| http://localhost:3000/app/recruiting | job openings; a job's page has Pipeline, Screening and Rubric tabs, and Fairness for HR and admins |
| http://localhost:3000/app/analytics | Analytics: the dashboards and Ask your data, for managers, HR and admins |
| http://localhost:3000/app/knowledge | the policy library; a policy's page with its viewer |
| http://localhost:3000/app/knowledge/ask | Ask policies; also `/app/knowledge/playground` for HR and admins |
| http://localhost:3000/app/vera | Vera (⌘J or Ctrl+J opens Vera's drawer on every other app page, and here focuses the message box); also `/app/vera/runs`, your runs, each with its Inspector |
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
| `make e2e` | the browser tests on the replay stack: run `make up-replay` first (after `make destroy` if the database was seeded on another day); it restarts the API on the recordings beside a fake trace receiver |
| `make lighthouse` | a Lighthouse audit (desktop) of the landing page against the running stack |
| `make up-replay` / `make up-record` | the stack on the frozen clock's anchor date, answering model calls from the committed recordings, or recording the ones they lack (`LLM_RECORD_SOURCE=fake` or `live`) |
| `make cassettes SOURCE=fake` | record what every suite's recordings lack (the seed, the RAG, agent, screening and text-to-SQL dev splits, the browser tests, the memory probe), then tidy them; `SOURCE=live` needs the keys in `.env`; it deletes the local database |
| `make eval SUITE=rag SPLIT=dev MODE=replay` | run an eval suite in a database of its own (the screening suite needs none) and write its report (`MODE=fake` needs no recordings) |
| `make eval-record SUITE=rag SOURCE=fake` | record what replaying a suite's dev split lacks, resuming a stopped run |
| `make eval-replay-all` / `make eval-planted` | replay all six suites' dev splits offline / check that each planted regression is caught |
| `make eval-live SUITE=rag SPLIT=dev` | run a suite on the live models within half of each free model's limits, resumable (needs the keys in `.env`) |
| `make verify-report REPORT=evals/reports/<run>` | check a report against the code, data and models it names |
| `make obs` / `make obs-down` | metrics, Prometheus and Grafana next to the local stack, on 127.0.0.1 / stop them |
| `make load SCENARIO=browse` | a k6 load scenario against the stack started with the load overlay (`infra/compose.load.yml`) |
| `make memory-probe` | the API under 512 MiB without swap: one policy upload, its ingestion, five answers, one turn with Vera and one Ask your data question, failing above 450 MiB |
| `make anchor-date` | print the frozen clock's anchor date |
| `make help` | every command |

## Project layout
```
backend/     the API and the worker: FastAPI app (src/verve), jobs, Alembic migrations, tests
evals/       VerveBench, the evaluation suite (its fixed test date lives in anchor.yaml)
frontend/    the Next.js web app and its server-side route handlers
infra/       Dockerfiles, the compose stack and helper scripts
docs/        architecture overview, evaluation and decision records
```

## Roadmap
| Version | Theme |
|---|---|
| v0.1.0 | Foundations |
| v0.2.0 | Identity, role-based access, row-level security and the organisation |
| v0.3.0 | Time, leave and approvals |
| v0.4.0 | Payroll, performance and announcements |
| v0.5.0 | Recruiting, careers page and onboarding |
| v0.6.0 | LLM gateway and knowledge retrieval with citations |
| v0.7.0 | Vera, the copilot, with human-in-the-loop approvals |
| v0.8.0 | AI-assisted recruiting and analytics |
| v0.9.0 | MCP server and guardrails |
| **v0.10.0** | **Quality, observability and resilience** (this release) |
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
