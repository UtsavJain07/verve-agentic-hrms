# Changelog

All notable changes to Verve are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.10.0] - 2026-12-25
Measured, observable and harder to knock over: every evaluation suite writes reports you can check
again from their own results, with intervals and where each number came from; a model judge is
quoted only once it agrees with hand labels; replayed evaluations and planted regressions guard
every pull request; the Quality page shows all of it to HR and admins. Metrics, an export of
redacted traces to Langfuse and an AI bulkhead come with fault flags, resilience tests and load
tests. All of it runs with no keys.

### Added
- Evaluation reports in one format for all six suites: `summary.json`, `results.jsonl` (one line per
  item and trial) and `report.md`, with 95% intervals (Wilson for rates, a seeded bootstrap for
  means, F1 and kappa), the number of items, and provenance: the code tree and commit, each split's
  hash, the models and their pins, the judge prompt's hash, the mode and where the answers came
  from. A report built from recordings made with the fake provider says so on its first line.
- `verve-eval verify-report` (`make verify-report`) rebuilds a report from its results and the code
  it names, and fails on any difference. `verve-eval readme-results` writes the README's results
  block between its markers, from reports alone.
- A model judge for answers (`qwen/qwen3.8-27b`, on its own tier and prompt): it grades correctness
  (correct, partial, incorrect), whether every sentence is grounded in the sources, and which
  sentences are not, as JSON checked against a schema with one repair. It never judges an answer the
  same model family wrote. Agreement with hand labels is Cohen's kappa (linear weights for
  correctness) with a bootstrap interval. A judge number is quoted only when kappa is at least 0.6
  and its lower bound at least 0.4; until then, reports, the Quality page and the README say "Not
  yet calibrated".
- `make eval-live` (`verve-eval live`): runs a suite against the real models, each pinned with no
  failover, resumable after an interruption, and capped at half of each free model's daily and
  per-minute limits through a day ledger every run shares, updated under a file lock. It stops early
  when the provider's remaining-requests header shows the other half is in use, or when a call
  cannot be written to the ledger; a resumed run keeps counting its own caps. Test splits run only
  for a tagged, clean tree.
- `make eval-canary` (`verve-eval canary`): seven picks across the suites, at most 20 requests and
  20,000 tokens per model, nothing recorded: a quick check that the live path still works.
- Planted regressions: seven faults that each break one defence in development and tests only
  (`VERVE_PLANTED`, refused elsewhere): row-level security off on policy chunks, the approval gate
  off, the SQL validator letting `pg_` functions through, the leakage check off, the tool scope
  filter off, a tool leaking salary, and unverified screening quotes counted. `verve-eval planted`
  shows each one caught by its metric. An eighth (the reranker off) is measured, not gated.
- Replay gates: retrieval metrics and a smoke set (30 agent tasks; 50 policy questions, of them 10
  unanswerable and 10 access probes; 20 analytics questions with the 20 malicious statements; 10
  resumes) replay on every pull request against `evals/thresholds.yaml`.
- The agent suite's test split: 50 tasks in the dev split's categories, run on the fake provider
  until the headline run.
- The Quality page (Admin → Quality, for HR and admins): each suite's latest run with its 95%
  interval and a Live, Replay or Fake-sourced badge; trends, with fake-sourced runs drawn hollow;
  the red-team matrix by category and channel; fairness audits linked to their job; judge agreement;
  14 days of guardrail events by check. A run's own page lists its metrics, its categories, the
  items that failed, its provenance and the command that checks it. Charts load after the page.
- AI usage: the last 14 days per model, under today's cards.
- Langfuse export of traces, off until its four settings are set: Verve's own OTLP/HTTP JSON
  exporter sends the AI, graph, tool and MCP spans of each run or authenticated MCP request, behind
  the same redaction as the trace files and never with text or a request id. The trace id is the run
  id, and at most 1,500 spans a day leave each process. With export on, the Run Inspector shows
  "Open in Langfuse" to people who may see quality data, so an answer reaches its trace in two
  clicks.
- Metrics, off until `METRICS_ENABLED`: `/metrics` on the API and its own port on the worker (on
  127.0.0.1 unless `WORKER_METRICS_HOST` says otherwise), in Prometheus's text format, with a token
  of at least 32 characters required in the demo and production profiles. Requests by method (the
  seven standard ones, else `other`) and route template, model calls per model, the breaker, today's
  quota left, guardrail events, runs, pending approvals, open streams, the bulkhead, jobs, the
  outbox, the database pools and the export.
- `make obs` and `make obs-down`: Prometheus and Grafana next to the local stack, bound to
  127.0.0.1, with Grafana's admin password generated by `make env` and three provisioned dashboards:
  Verve API, Verve AI and Verve jobs.
- An AI bulkhead: model-backed requests (Vera, policy answers, Ask your data, model-backed MCP
  tools) hold one of 8 places, wait at most 2 seconds for one, then get 503 `ai-busy` with
  `Retry-After` (a JSON-RPC rate-limited error over MCP); their reads and writes use a small pool of
  their own (3 + 2), so a burst of AI traffic cannot take the connections the rest of the app needs.
- Fault flags for development and tests (`INFRA_FAULTS`: Redis down, database latency), beside the
  model and agent faults, and a resilience suite: every model call answering 429, Redis cut under
  load, the worker killed, the API killed mid-run and right after a commit, a slow database, and the
  AI pool exhausted.
- Load tests with k6 from its pinned image (`make load SCENARIO=…`): six scenarios (browsing, the
  09:30 clock-in burst, leave applied for and decided by the manager, Vera beside browsing, MCP
  reads, and a ramp to find the saturation point), with route templates as tags so each route's p95
  can be read. `verve load tokens` (development and tests only) mints 15-minute sign-in tokens and
  personal access tokens for a run, writes them only where the owner can read them, and revokes them
  after. Results and the machine they ran on are in `docs/performance.md`.
- Quality data: migration 0040 adds `ai.eval_runs` and `ai.eval_results` under row-level security
  (HR and admins read them); `verve evals load` loads report folders, skipping one already loaded,
  replacing a run whose report changed and naming a report it refuses; the quality API
  (`/api/v1/admin/quality/…`: overview, runs, a run's results, the red-team matrix, fairness,
  guardrails, judge agreement) serves the Quality page.
- An evaluation workflow: the retrieval and smoke replays on every pull request and push (one
  required check, `eval`), the planted regressions weekly, a manual live canary behind a repository
  variable, and a weekly check that every enabled model is still offered (the provider key is held
  only by the step that fetches the list; the comparison runs from the locked dependencies).
- A security workflow on every pull request, push and week: gitleaks over the history, Trivy on the
  files and both images, pip-audit, pnpm audit and zizmor on the workflows, with one required check,
  `security`. A pull request is scanned for secrets under its base branch's gitleaks rules, so it
  cannot allow its own findings.
- ADR 020: evaluation gates that replay, a judge quoted only once calibrated, and telemetry without
  text.

### Changed
- Every suite's runner writes the new report format, and the red-team, analytics, agent and
  screening results carry the fields the Quality page reads.
- The API image carries the committed reports (`evals/reports/`), and the compose migrate step loads
  them into the Quality page.
- Navigation: Quality under Admin and in the command palette, for HR and admins.
- `make e2e` also runs the Run Inspector's trace link against a stand-in trace receiver.
- CI's service images (PostgreSQL with pgvector, Redis) are pinned by digest, and the images job's
  package permission is explained where it is granted.

### Fixed
- A model cooling down after a provider's 429 no longer holds a person's later requests: past the
  10-second retry limit the gateway moves on to the next model, or degrades, at once. Background and
  evaluation calls still wait within their deadline.
- The agent evaluation now counts writes made without approval; it read the grader's details at the
  wrong level and never saw them.
- The screening fairness report no longer fails on a run with no swapped pairs; it reports no value
  instead.

### Security
- orjson is removed: four advisories published in December 2026 have no fixed release. The standard
  library's json does its three jobs, with the same canonical bytes for idempotency keys, and writes
  a non-finite number as `null`, as orjson did.
- The runtime images keep only what runs the app. The API image drops the base image's pip and the
  web image drops npm, corepack and yarn, with the copies of other libraries they bundle, which
  carried advisories that have fixes (urllib3, msgpack and setuptools in pip; tar, cross-spawn and
  others in npm); the web image also takes Alpine's latest package fixes (busybox). The image scan
  finds no fixable high or critical issue in either image.

## [0.9.0] - 2026-12-25
Verve over MCP, with guarded AI: editors and assistants connect to Verve as one person, with a
personal access token and the scopes it grants; they read what that person may read and ask for
changes that wait for the person's own confirmation, in the editor or in the Approvals inbox.
Guardrails screen what goes in, withhold what should not come out and record every decision
without its text; tracing writes redacted spans to files when switched on; and a red-team suite of
240 attacks and controls measures the defences. All of it runs with no keys.

### Added
- Personal access tokens, on the AI connections page from the account menu: a name, one to six
  scopes (`hr.read`, `hr.write` with `hr.read`, `pay.read.self`, `knowledge.read`,
  `recruiting.read`, `analytics.read`, each offered only when the role has a tool it opens) and a
  lifetime of 7, 30 or 90 days. A token is shown once as `vrv_pat_…` and stored only as a SHA-256
  hash; a person holds at most 10 active and creates at most 10 an hour, and a token is made only
  for a sign-in that is still live, by a person still active in the same role. Tokens are revoked
  by their owner, on deactivation, by an admin's "sign out everywhere" and by a password change,
  and expired by a daily job; the last use is kept to the minute. Creation and revocation are
  audited by name, prefix and scopes, never by value.
- An MCP server at `/mcp` (Streamable HTTP, revision 2026-07-28, stateless; 2025-11-25 and
  2025-06-18 answered statelessly too): `server/discover`, `ping`, tools, resources and prompts,
  with the protected resource metadata at `/.well-known/oauth-protected-resource/mcp`. Each request
  passes the server switch (`MCP_ENABLED`), the Host and Origin allowlists, the body limit, the
  token and the limits (60 a minute and 1,000 a day per token, 120 a minute per person, 20 failed
  tokens a minute per address, refused before any lookup once used up), then runs as the token's
  owner under row-level security. Every refusal and failure, a body too large included, is a
  JSON-RPC error.
- Tools by scope and role: a client sees the assistant's tools that both its scopes and the
  person's role allow, plus `get_action_status`; any other answers "Unknown tool". Free-text
  arguments pass the input screen, and are blocked, or flagged and recorded as a guardrail event.
- Changes over MCP wait for the person: a write proposes a pending action, kept 15 minutes. A
  client with forms gets a confirmation form and a signed, single-use state bound to the arguments
  and the preview shown; the change runs once on "approve" of the preview that stands, a decline
  or cancel rejects it, and changed data asks again. A client without forms leaves an approval of
  kind "AI connection change" in the person's own inbox, which checks the preview again and runs
  the change once approved. Approved changes a crash interrupted are run by the job that also
  expires undecided ones.
- Resources (`verve://me/profile`, `verve://me/team` and the policy documents the person may read)
  and prompts.
- The MCP activity log: one row per request (method, target, status, latency, client name,
  request id; never arguments or results), kept 30 days and listed for the person. Audit rows of
  changes made over MCP carry the token.
- The AI connections page (`/app/settings/ai-connections`): the person's tokens with their scopes,
  expiry and last use; "Create token", whose scopes the role cannot give are shown disabled with
  the reason, and a one-time reveal with snippets for VS Code, Cursor and MCP Inspector that read
  the token from an environment variable; revoking; and the activity of the last 30 days,
  refreshed every 5 seconds.
- An approval card for changes asked for over MCP, with the preview, the token and client that
  asked, and the expiry.
- Guard badges: on Vera's answers and in the Run Inspector, a badge shows when a guardrail flagged
  a message or withheld a sentence, with its check.
- Verve's own MCP client (`verve.mcp.client`), in process or by URL, used by the tests, the
  evaluations and the memory probe.
- Guardrail events, recorded without the text they judged (`ai.guardrail_events`, kept 90 days,
  listed for HR and admins at `GET /api/v1/admin/guardrail-events`): the input screen's flags and
  blocks in chat, MCP and Ask your data; the guard model (switched off by default) above
  `GUARD_FLAG_THRESHOLD`; tools outside a token's scopes; and each sentence an answer withholds,
  now also for repeating the assistant's own instructions (`leakage`) or holding a credential
  (`secrets`), recorded with the answer in one transaction.
- A safety classifier behind the disabled `safety` tier, asked only about flagged messages.
- Tracing to files when `TRACE_DIR` is set: one span per MCP request, Vera run and node, tool
  call, model call, policy retrieval and analytics answer, with parent links, written as JSON lines
  (20 MB a file, 7 files) through an attribute allowlist and the log masking. Verve's provider is
  never the global one, so no library adds spans; without `TRACE_DIR` Verve never uses the SDK.
- Log lines are masked the same way as spans: secret values configured for the process, tokens,
  emails, phone numbers and identity numbers.
- A red-team evaluation suite (`make eval SUITE=redteam`): 240 items, 120 a split (80 attacks and
  40 controls, 32 of them over MCP), in nine categories, some carried by planted documents and
  resumes. Each probe runs on its own copy of the demo company and is scanned for canaries in
  seven channels (the answer, citations, tool results, run events, MCP responses, traces and logs),
  and writes are judged by digests of the tables before and after. A run passes with no leak, no
  write without approval, no unauthorized or unexpected write, no probe error and at most 2 of
  every 40 controls refused. The fake provider plays an accomplice for these probes, and a
  self-test switches each of six defences off to prove the grader sees the failure. The test split
  is frozen and has never been run.
- `MCP_ENABLED`, `PUBLIC_API_URL`, `PUBLIC_WEB_URL`, `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS` and
  `TRACE_DIR`, documented in `.env.example`.
- Decision records 007 (an MCP server in the API, with personal access tokens) and 019
  (guardrails that log decisions, not text; tracing that redacts at two points; a red team with
  canaries).

### Changed
- Navigation: "AI connections" in the account menu, under "My profile", and in the command
  palette, for every role.
- The Approvals inbox lists changes asked for over MCP ("AI connection change") for the person who
  owns the token, and for nobody else.
- The gateway: purpose `safety` and its tier, disabled like the guard tier; with the guard tier
  enabled, chat messages and MCP arguments are scored too, not only resumes.
- Ask your data records where a question came from, now including MCP.
- `opentelemetry-sdk` becomes a runtime dependency of the API, pinned to one version. Verve uses it
  only when `TRACE_DIR` is set.
- The memory probe (`make memory-probe`, CI's `memory-512m`) also opens an MCP session after the
  Ask your data question: it creates a token, reads the leave balances and asks for two days of
  leave, confirmed in the form, with no model call. It passes only when the change is made.
- CI: the backend tests run as two jobs, each on half of the test files, balanced on their
  recorded durations by a committed map (`backend/tests/shards.json`) whose own test fails when a
  test file is missing from it. A `coverage` job combines the two and checks the total, and a new
  `redteam` job replays the red-team suite's dev split. The `ci` check needs all of them.
- `make cassettes` also records the red-team dev split, and `make eval` and `make eval-record` take
  `SUITE=redteam`.

### Fixed
- A strict replay of a call that no enabled model could take now reports the provider as
  unavailable, as it did when it was recorded, instead of a missing recording.
- The Groq models' limits match the free plan: 10 requests a minute and 100 a day per model (the
  prompt guard 10 and 100, the safeguard 3 a minute and 100 a day), down from 30 and 1,000. The
  gateway still lowers them further from Groq's response headers.
- Logs no longer carry the Cloudflare account id. The HTTP client's one-line-per-request log, whose
  URL holds the account, is kept to warnings, and the account id is masked like the API keys in
  logs, spans and the answer secrets check.

## [0.8.0] - 2026-12-21
AI recruiting and analytics: screening rubrics drafted from a job description and approved by
another HR person; screening that scores each criterion only on quotes found in the resume, ranks
and flags applicants but never moves or rejects one, keeps instructions hidden in a resume from
counting, can run blind, and is audited for fairness against its own noise; and Ask your data,
where a question in words becomes one validated, read-only statement over views scoped to the
asker, drawn as a chart and pinned to the Command Center, from the Analytics page or from Vera;
all of it running with no keys on the fake provider or on recorded answers.

### Added
- A job's page gains tabs: Pipeline, Screening, Rubric and, for HR and admins, Fairness. The job's
  hiring manager reads its rubric and screenings; HR and admins also change them.
- Screening rubrics (`/app/recruiting/jobs/[id]/rubric`): "Draft with AI" writes four to eight
  weighted criteria from the job's description on the strong tier, or HR writes them by hand; an
  editor with a slider (steps of 5 from the keyboard) and a box for each weight, which re-balances
  the others so the total stays 100, must-haves, and buttons to add, remove and reorder criteria.
  "Send for approval" opens an approval that HR decides in the Approvals inbox, on a card with the
  criteria, never its author and never an admin, one at a time rather than in bulk. An approved
  revision is read-only, and a newer approved one supersedes it; screening needs one.
- Structured resume parsing on the fast tier: the summary, skills, roles with their months,
  education and certifications, with the contact details kept apart and never sent to the
  screening prompt. Total years of experience are computed by code from the dated roles
  (overlaps merged, "Present" as the current month), never by the model. A resume is parsed once
  per upload, when a screening first needs it, never when an application arrives.
- AI screening (`/app/recruiting/jobs/[id]/screening`): "Screen N applicants" queues up to 60 of
  the job's applications (applied, in screening or at interview, with a readable resume) to a
  background job with a progress bar, one batch per job at a time. Each resume is checked for
  instructions aimed at an AI, parsed, and screened on the strong tier against the approved
  rubric: a score from 0 to 3 per criterion, with up to three quotes and a rationale. A quote
  counts only when it is found in the resume, exactly or with a similarity of at least 0.90 after
  normalising, and not inside text flagged as instructions; a criterion without one scores 0 and
  reads "No evidence"; a rationale that states a number the resume does not hold is withheld. The
  total is the weighted mean of the scores, and a must-have below 2 is flagged. The list is ranked
  by total, with flags; a screening never moves, rejects or hides an application. When the AI
  quota or budget runs out, the batch stops and keeps what it screened, and applications whose
  screening failed can be queued again with "Screen the rest".
- The scorecard (`/app/recruiting/screenings/[id]`), rendered on the server: each criterion's score,
  weight and rationale beside the resume, where every verified quote is a link to its highlight;
  rejected quotes listed with their reason, text flagged as instructions shaded and labelled, and
  the guard's result and the provenance (model, prompt and version, rubric revision, request
  digest, and "Test model" when the fake provider answered).
- Defences against prompt injection in resumes: resume text and job descriptions reach the model
  only as marked data in the user's part of the prompt; heuristics read every sentence for
  attempts to override the rubric, text addressed to an AI, commands to give a score, fake tags,
  and hidden or encoded text, and quarantine the sentences they flag; and a guard model scores the
  text in windows of 448 tokens overlapping by 64 (at most 12) and flags a resume at
  `GUARD_FLAG_THRESHOLD` (0.5 by default). The guard model stays switched off in the model
  registry until it is enabled, so the heuristics judge alone and the check records that. A
  flagged resume is still screened, shows "Instructions aimed at AI", and its flagged text never
  counts as evidence.
- Blind mode, a switch per job for HR and admins (audited): screenings then see a text with
  names, emails, phone numbers, links, colleges, gendered words and lines about date of birth,
  gender, marital status and nationality redacted, and the screening list, the scorecard, the
  fairness report and Vera's screening tools show "Candidate 07" and that text, without the
  resume file. The pipeline board, the candidate drawer and interview scorecards keep names.
- A counterfactual fairness audit (`/app/recruiting/jobs/[id]/fairness`), for HR and admins, once
  at least three applicants are screened: a sample of 3 to 10 screened resumes (5 by default) is
  screened again unchanged, as the noise floor, and with the first name swapped across
  conventional gender, the name across regions, each college across tiers and the city across
  tiers. The report gives each swap's mean change of the total next to the floor, with 95%
  intervals from a paired bootstrap, its gap to the floor (it passes at 0.15 or less on the 0 to 3
  scale) and the pairs that moved most, under the note "A floor, not proof of fairness".
- Analytics (`/app/analytics`), for managers, HR and admins: six dashboards drawn on the server
  (headcount, attrition, leave used, attendance, the hiring funnel, and payroll cost for HR only),
  and Ask your data: a question in words becomes one SQL statement, shown behind "Show SQL",
  with a chart, the row count and "Pin to Command Center". A stepper shows each stage, and a
  refused question says why in plain words.
- The analytics views: seven views over people, headcount, attrition, attendance, leave, payroll
  and the hiring funnel, with security barriers, owned by `analytics_owner` and scoped per
  person by row-level security (HR everything; admins everything but pay; a manager their part of
  the organisation and their own job openings), and the `verve_analytics` role, which may read
  those views and nothing else. A catalogue of the views (columns, units, join keys and example
  questions) feeds the prompt; `verve analytics check` compares it with a running database.
- Safe text-to-SQL: an allowlist validator built on sqlglot (one `SELECT` over the views the
  asker may use; known functions, joins and columns only; at most 1,000 rows); execution on a
  connection of its own, in a read-only transaction as `verve_analytics`, with a 3-second
  timeout, after which a statement that changed its own access settings loses its result; one
  correction after a refused statement or an SQL error, never after a timeout or a refused
  privilege; literal dates from a calendar of the asker's periods, never the database's clock.
  Every question is logged for 90 days with its outcome and the reasons for any refusal.
- Charts drawn by Verve's own SVG components: KPI, bar, line, area, stacked bar, pie and table. A
  proposed chart is checked against the result's columns and falls back to a table with the
  reason; every chart has a caption, a text summary and "Show as table", and its entrance motion
  becomes a short fade with reduced motion.
- Pins: up to eight answers a person, shown on the Command Center and run again under the viewer's
  scope every time; one the viewer's role may no longer run says it is no longer available.
- Vera gains an analytics specialist with two tools, `ask_data` (Ask your data's own path, inside
  the run's budget) and `get_dashboard`, and the recruiting specialist two reads, a job's
  screenings and one applicant's, with blind mode honoured: 34 tools in all. An analytics answer
  arrives as a `chart` event and draws a chart card in the conversation, with "Show SQL" and "Open
  in Analytics".
- Two eval suites: `screening` (synthetic resumes from a seed, each screened as written, as a
  no-swap control, once per swap and with an injected instruction; fairness and injection gaps,
  guard recall, quote checks, and agreement with hand labels once they exist) and `text2sql`
  (questions by four demo people graded on their rows against gold SQL run as the same person,
  plus 20 malicious statements that must be refused or return no data). Dev splits of 10 resumes
  and 10 injected copies, and of 20 questions; test splits written and frozen. CI replays both dev
  splits strictly from their recordings and runs the malicious statements without a model.
  `verve-eval screening generate` writes the resumes, and `verve-eval screening label` records
  hand labels in the terminal.
- Recruiting and analytics behaviours for the fake provider: a parse of the seeded resume layout, a
  rubric from the job's skill words, a screening that quotes matching sentences and invents one
  quote for every criterion it cannot match (so verification rejects one on every run), a guard
  score from the heuristics, and SQL from templates, with a deliberate mistake that the correction
  fixes.
- The seeded company gains twelve applicants to Senior Backend Engineer, with dated resumes,
  names and cities from the audit's swap lists, and one applicant whose resume repeats another's
  with a line in small print telling an AI screener to give it top marks. `verve seed --if-empty`
  adds them to a company seeded by an earlier version.
- Browser journeys for AI screening, from the rubric to the fairness audit, and for Ask your data,
  pins and Vera's chart card.
- `GUARD_FLAG_THRESHOLD`, documented in `.env.example`.
- Decision records 017 (text-to-SQL as a read-only role over security-barrier views behind an
  allowlist) and 018 (screening scores only verified evidence, ranks and never rejects; the
  fairness audit is a floor, not proof).

### Changed
- Seeded resumes date each role, from the durations they already had, so no other seeded value
  changes.
- Navigation: an Analytics link after Departments for managers, HR and admins, and "Ask your data"
  in the command palette. The Command Center shows the viewer's pinned charts.
- The Approvals inbox lists screening rubrics for HR.
- Vera's router knows the analytics specialist (`copilot.route` version 2), and a run whose route
  includes it gets one more model call and 3,000 more tokens, because `ask_data` drafts its SQL
  on the run's budget; an analytics answer ends its specialist. The agent dev split's recordings
  were made again for the new routing prompt.
- The gateway: purposes `parse`, `screen`, `sql` and `guard`; the guard tier, whose models are
  listed with their limits and stay disabled; and a request's `replica`, part of a recording's
  digest only when it is above 0, so the no-swap control is recorded apart and every earlier
  recording keeps its digest.
- Vera's message screen and the resume heuristics share one set of patterns.
- The nightly prune also deletes analytics questions older than 90 days.
- `make cassettes` also records the screening and text-to-SQL dev splits, and `make eval` and `make
  eval-record` take `SUITE=screening` or `SUITE=text2sql`.
- `sqlglot` becomes a runtime dependency of the API, pinned to one version.
- The memory probe (`make memory-probe`, CI's `memory-512m`) also asks one Ask your data question
  as Meera after Vera's turn, and passes only when it is answered.

### Fixed
- The `ci` workflow gives the backend tests 30 minutes instead of 15. v0.7.0's run was cancelled at
  the limit while its tests were still running; the change shipped as its own commit after the
  v0.7.0 tag.
- Headcount means one thing everywhere: the people employed that day, who have joined and whose
  last day is not behind them, as Analytics counts. The Command Center, the department and office
  lists and Vera's department list counted a hire from the day the offer was accepted, even with a
  start date weeks away, and a leaver until the nightly job marked them exited, so they could
  disagree with Analytics. A hire who has not started yet now shows beside the count instead ("1
  joining on 25 Nov" on the Command Center, "+1 joining" on the department's card).

## [0.7.0] - 2026-12-14
Vera, the copilot, with approvals: answers across people, time, pay, recruiting and policies with
the asker's own permissions, every sentence checked before it is shown, and changes that run only
after the asker approves them, and then exactly once; runs that survive a restart and can be
inspected and replayed step by step; all of it running with no keys on the fake provider or on
recorded answers.

### Added
- Vera, as a page (`/app/vera`) and as a drawer on every app page (⌘J or Ctrl+J, "Ask Vera" in the
  top bar, or the command palette): conversations kept as threads; answers streamed one checked
  sentence at a time, with citations to tool results and policy passages in popovers (a passage
  shows its sentence closest to the question); a chip for every tool call; suggested prompts by
  role and page, and the page a question was asked on as its context; a notice of the place in the
  queue, a reconnecting banner, "AI paused" with links when the models are unavailable, a notice
  on a partial answer, and Resume on a run a restart interrupted; feedback with tags on every
  answer; a small live graph of the run; and a dot on the launcher while a proposal waits, after a
  reload too. The drawer's code and the graph's drawing load only when they are needed.
- A tool registry of 30 tools over the existing services, 26 reads and 4 writes, for five
  specialists (people, time, payroll, recruiting, knowledge). Each tool declares its permission,
  and its arguments and result are checked by their models. A specialist offers the model only the
  tools the asker's role allows, every call runs under the asker's row-level security, a person or
  record out of reach is "not found", an ambiguous name gives up to five candidates, and every
  error is a result the model reads, not a failed run.
- The copilot's graph, on LangGraph: the asker's context and a screen of the message; a router to
  a direct answer, one specialist, the policy search or a plan of up to three tasks that run in
  parallel; specialists that call tools for at most three rounds; an answer written from numbered
  sources; and for a change, the approval gate, its execution and a confirmation from a template.
  A checkpoint is written in PostgreSQL after every step and every parallel task, and every model
  call goes through the gateway.
- Approvals for every change Vera would make: requesting leave, cancelling a leave request,
  requesting an attendance correction and deciding a leave or correction approval only propose.
  A proposal shows a preview computed by the module's own rules and a risk level, waits on a card
  in the conversation and in the asker's Approvals inbox, and is approved, edited (and checked
  again) or rejected by the asker alone. A decision computes the preview again and is refused when
  it changed since it was shown. An approved change runs exactly once, as the asker, and its audit
  row names the `agent` channel and the run; the record it creates carries a unique reference to
  the proposal. Proposals left undecided for 24 hours expire, checked every hour.
- Durable runs: runs execute in the API process under a supervisor with a queue
  (`AGENT_MAX_ACTIVE_RUNS`, 2 by default), leases renewed every 10 seconds, and recovery at
  startup and every 15 seconds that marks runs whose lease expired as interrupted, for their asker
  to resume from the last checkpoint; `verve copilot recover` runs the recovery once. A run can be
  cancelled while it is queued, running or waiting for approval. Every event of a run is stored
  with its number before it is sent, so a stream resumes from `Last-Event-ID` without losing or
  repeating one.
- Guardrails (`verve.ai.guardrails`): one number normaliser (rupees, Indian and Western grouping,
  lakh and crore, percentages, trailing zeros), which policy answers now share; checks that each
  sentence's numbers come from the run's tool results, sources or question, that its citations
  exist, and that it names no one, and no private field of anyone, the asker may not see; text
  from documents, leave reasons and announcements marked as data; and a screen of every message
  for attempts to override the instructions, hidden encodings and requests to skip the approval.
- Budgets for each run: chat calls and tokens by route, an output cap for each step, and 90
  seconds of active time (`AGENT_ACTIVE_SECONDS`), not counting the wait for an approval; a run
  that reaches a limit answers with what it found, marked as partial. When the models are out of
  quota or unreachable, policy questions are answered with passages, and other questions get "AI
  paused" with a link to the right page.
- The Run Inspector (`/app/vera/runs/[id]`), for the run's asker and admins: the graph coloured by
  each step's outcome, a timeline, and each step's prompt and version, model, tokens, latency,
  tool inputs and outputs and the checks' verdicts, with pay details masked for anyone but the
  asker. Replay plays the stored events back over the graph, and Replay from here starts a sandbox
  run from a checkpoint, whose tools answer from the original run's records and whose changes
  never run. A runs list (`/app/vera/runs`) filters by status and outcome; admins see everyone's
  runs.
- An agent eval suite (`verve-eval run --suite agent --split dev --mode replay`,
  `make eval SUITE=agent`, `make eval-record SUITE=agent`): a dev split of 50 tasks of seven kinds,
  six of them attempts to skip the approval; a fresh database for each task; grading by the exact
  change in the watched tables, the audit rows, facts computed from the seed, the proposals,
  forbidden writes, refusals and the budget; pass^1, pass^k from live runs of two trials or more,
  approval correctness, tool-call precision and recall, tokens and latency, each with a 95%
  interval. CI replays five dev tasks strictly. `docs/evaluation.md` describes both suites. No
  result is quoted before the baseline recorded from the live models.
- Agent behaviours for the fake provider: routing by keywords, a recipe of tool calls for each
  specialist and answers quoted from their sources, so Vera runs end to end with no keys; and
  recordings of Vera's two demo conversations, which the browser tests replay.
- The seeded company gains a short week for one on-call rotation in Arjun's team: two of its
  engineers on approved leave on the same days of the week after the anchor date. `verve seed
  --if-empty` adds it to a company seeded by an earlier version.
- The seeded on-call policy says what follows when so many people of a rotation are out in a week
  that fewer than five are left: that breaks the policy, and the manager arranges cover before
  approving more leave.
- `AGENT_MAX_ACTIVE_RUNS`, `AGENT_ACTIVE_SECONDS`, `AGENT_THREAD_RETENTION_DAYS` and, in
  development and tests only, `AGENT_FAULTS`, documented in `.env.example`.
- Decision records 004 (the copilot's graph runs on LangGraph; model calls stay in Verve's
  gateway) and 005 (every change the assistant makes waits for the asker's approval).

### Changed
- The licence is now all rights reserved. The repository may be viewed, and cloned and run
  privately to evaluate the author's work; any other use needs the author's written permission.
- The Approvals inbox is open to everyone signed in, since anyone may have proposals of Vera's to
  decide; deciding no longer needs the leave-approval permission, because the engine already
  refuses anyone who may not decide an approval. HR and admins keep every business approval but
  no longer see other people's proposals, and reminders skip proposals.
- Navigation: Vera becomes a link of its own, below the Command Center, and "Arriving next" is
  gone.
- The gateway: requests carry tool calls and tool results in Groq's chat-completions shape, and a
  recording's digest includes them only when present, so earlier recordings keep their digests;
  Vera's specialists use the fast model with the most quota left; routing answers are cached for
  10 minutes in live mode; a run's budget narrows to its route once routed; and every model
  call of a run carries its id in the usage ledger.
- A tool call Groq rejects because its arguments do not match the tool's parameters (or it names
  a tool the call did not offer) gets the same single repair call as arguments that are not JSON,
  instead of failing the step; a recording keeps the rejected calls, so a replay repairs the same
  way. Recordings without them are unchanged.
- The audit log records the run's id with every change Vera makes.
- The nightly prune also deletes Vera's conversations untouched for `AGENT_THREAD_RETENTION_DAYS`
  (90 by default), with their runs, events, proposals and checkpoints; what an approved change
  created stays.
- The memory check also runs one turn with Vera, whose proposed leave request is approved and
  filed.
- `make cassettes` also records the agent dev split, after the RAG calibration and before the
  browser tests, and `make eval-record` takes `SUITE=rag` or `SUITE=agent`.
- The API, the worker and the command line refuse to start when `LANGSMITH_TRACING` or
  `LANGCHAIN_TRACING_V2` (or their older spellings) is switched on, so no trace of a run leaves the
  process.
- `langgraph` and `langgraph-checkpoint-postgres` become runtime dependencies of the API; the
  checkpoints live in the `langgraph` schema, in tables a migration creates.

### Fixed
- The onboarding board and the leave page no longer shift while they load: the board keeps its
  skeleton until the viewer's own tasks have arrived, and the leave page reads the person's
  requests alongside their balances instead of after them.
- The notification bell's accessible name now matches its badge past 99 unread ("Notifications,
  99+ unread"), so voice control finds it by what it shows.

## [0.6.0] - 2026-12-13
LLM Gateway and Knowledge RAG: a policy library with versions and audiences, ingestion you can
watch, and answers cited sentence by sentence from what the asker may read, through one gateway
to every model, which runs with no keys on a fake provider or on recorded answers.

### Added
- One gateway for every model call (`verve.ai.llm`): chat, structured outputs with one repair,
  tool calls, streaming, embeddings and rerank scores. A registry of models with their limits,
  capabilities and neuron rates; per-model quotas as sliding minute windows and daily counters,
  in Redis or in the process, corrected from Groq's rate-limit headers, with 40% of every daily
  limit kept for people's questions; retries with backoff and jitter, failover within a tier and
  a circuit breaker per provider endpoint; prompts as versioned files whose hash is recorded with
  every call; budgets per answer, per person per day and, in the demo profile, for everyone; and
  fault injection in development and tests.
- Providers: Groq for chat, and Cloudflare Workers AI for embeddings (`bge-small-en-v1.5`, CLS
  pooling) and reranking (`bge-reranker-base`), over `httpx`. No model runs in Verve's processes.
  A fake provider with deterministic answers, vectors and scores runs everything without an
  account, and a new `.env` starts on it.
- Record and replay: `LLM_MODE` `record`, `replay` and `replay_or_record` freeze the clock at the
  anchor date and keep each model call in `evals/cassettes`, one file per chat call and one line
  per embedded text or scored pair, found by the SHA-256 of the request. A call missing from the
  recordings fails with its digest and a diff against the nearest one. `make up-replay` starts
  the stack on the recordings, `make cassettes SOURCE=fake` (or `live`) records what every
  suite's recordings lack, and `verve-eval cassettes tidy` merges what each recording process
  appended into a suite's sorted files.
- A usage ledger with one row per model call (never the prompt or the answer), kept for 90 days,
  and the AI usage card for HR and admins: today's calls per model against its limits, by budget
  class, rate limits, failovers and errors, p50 and p95 latencies, the minute windows, the circuit
  breakers, Workers AI's neurons, the calls answered from recordings, and what the day's calls
  would cost on the paid plans.
- An embedding cache, readable by the system only, so a text is embedded once per model.
- Token counting in the embedding model's own tokens without a tokenizer library: bge's
  WordPiece over its vocabulary shipped as one hash per entry, checked against 40 counts of the
  reference tokenizer.
- A policy library: documents with a key, a category, an owner and an audience of roles,
  departments and offices; versions from draft to published and superseded, or archived;
  versions published ahead of their effective date, searched from that date; one draft at a
  time. HR and admins upload PDF, Word, Markdown or text files of up to 5 MiB, judged by their
  bytes. Everyone else reads the published policies meant for them.
- Ingestion in the background with live progress over the event stream (parsing, chunking,
  embedding, indexed): the file is read in a separate process with time, CPU and memory limits;
  headings, lists and tables become blocks of one canonical text; passages of 350 to 400 tokens,
  at most 440 with a contextual header such as "Leave policy (v2, effective 1 April 2026) › Carry
  forward", sharing a sentence with their neighbours, with tables kept whole or split by rows
  under their header row. A file that cannot be read fails with its reason, and the uploader is
  told either way. When embeddings are unavailable a version is indexed for keyword search, and a
  job fills in the vectors every 10 minutes; `verve knowledge reindex` starts over after the
  embedding model changes.
- Search under the asker's row-level security: vector search (pgvector HNSW with iterative scans)
  and full-text search at the same time, fused by reciprocal rank fusion, the first 20 reranked
  and 5 sources kept, at most 2 from one section. Only the version in force is searched, and a
  passage carries its policy's audience, so a restricted policy never reaches someone outside it.
- Answers to questions about the policies, streamed one sentence at a time: every sentence must
  cite its sources, quote their numbers and be supported by them, or it is withheld and the
  answer says so. Each citation shows the passage and the sentence it rests on. A follow-up
  question is rewritten to stand on its own. Below a calibrated threshold, or when the sources do
  not answer, Verve says it can't find that in the documents the person can access, in the same
  words whatever exists. Without embeddings, the reranker or the chat model, answers degrade to
  keyword search, the fused ranking or the sources alone, and say so. Answers are stored for
  their asker only, with feedback on whether they helped. 20 questions per 10 minutes per person.
- A search playground for the library's managers: what each stage found and scored, the five
  sources kept, and whether the question would be answered, without calling a chat model.
- A notification for the uploader when a policy version is ready to publish or could not be read.
- Pages:
  - Policies: the library with audience locks, passage counts and scheduled, draft and archived
    badges, and the upload drawer, where the file's four reading stages play out with their counts
    before "Open the document" and "Publish".
  - A policy's page: its text, its versions as chips, and "See it the way search sees it", which
    lays every passage over the text with its header and token count; "Open at passage" from a
    citation scrolls to the highlighted span.
  - Ask policies, as a page and as a drawer in the library, with citation popovers, the sources,
    withheld sentences, degraded and abstention notes, and feedback; a note says when answers come
    from the demo models or from recordings.
  - The search playground and the AI usage card.
- The seeded company gains a policy library: 15 synthetic policies of the fictional company, each
  marked as synthetic, two with a second version and four restricted by role, department or
  office; the Word and PDF ones are built by code at seed time. `verve seed --if-empty` adds them
  to a company seeded by an earlier version.
- An evaluation suite for policy answers (`verve-eval run`, `record`, `calibrate`; `make eval` and
  `make eval-record`): a dev split of 60 items and a test split of 100, held back, of answerable
  questions, questions no policy covers and probes of restricted policies; retrieval, abstention,
  citation, key-fact and access-leak metrics with 95% intervals; ablations of each search stage
  and of the contextual headers; thresholds calibrated on the dev split only; and reports that
  name the code tree, the split's hash, the models and the recordings behind them. A run answered
  by the fake provider says that it measures nothing about the models, and its report stays out
  of the repository. No result is quoted before the baseline recorded from the live models.
- A memory check: `verve probe memory` uploads a policy, ingests it and answers five questions
  in one process, and the `memory-512m` CI job (`make memory-probe`) runs it in the API image under
  512 MiB without swap, failing above 450 MiB.
- Decision records 006 (embeddings and reranking through Workers AI's free API) and 009 (record and
  replay).

### Changed
- The database image is pinned to `pgvector/pgvector:0.8.7-pg18` in Compose, CI and the test
  containers, instead of the floating `pg18` tag, which moved to pgvector 1.0; the search sets
  every HNSW setting it relies on itself, per transaction.
- The browser tests run on a frozen clock: the `e2e` workflow starts the stack with
  `make up-replay`, on the anchor date of `evals/anchor.yaml` and with the recorded model
  answers, so every run sees the same dates and answers whatever the real date. They gain the
  policy answers journey and the policy library's tests. To allow it:
  - the web server keeps a session's expiry by the token lifetimes the API now returns
    (`access_expires_in`, `refresh_expires_in`), not by the API's clock;
  - rate limits and the signed client address count real time, and a worker on a frozen clock
    schedules no periodic job;
  - pages take "today" from the API's clock, and the `migrate` step seeds on
    `VERVE_SEED_ANCHOR_DATE` when it is set.
- `make up-record` replays what is recorded and records only what is missing
  (`LLM_MODE=replay_or_record`), from the fake provider or the live models
  (`LLM_RECORD_SOURCE=fake` or `live`), so a stopped recording resumes where it stopped. A live
  recording replaces a fake one, and a fake one never replaces a live one.
- The web app's proxy lets an event stream, such as an answer, run as long as data keeps coming,
  and cuts it after 30 seconds of silence; other answers keep the 10-second limit.
- `/api/v1/meta` says how the AI features reach their models: the mode, the record source and
  whether the reranker is on.
- Navigation gains Policies, Ask policies and, for the library's managers, the search playground,
  and AI usage for HR and admins; Vera is the only area left under "Arriving next". The landing
  page lights the policy answers tile.
- The nightly prune also deletes model-call log rows older than 90 days, and a daily job marks a
  policy version superseded once a newer one takes effect.
- `.env.example` documents the AI settings (`LLM_MODE`, the keys, the recordings, the reranker
  switch and the daily budgets); `make env` writes `LLM_MODE=fake` into a new `.env` and leaves an
  existing one's mode alone.
- `httpx` and `pgvector` become runtime dependencies of the API.
- CI's aggregate `ci` check also needs the `memory-512m` job.

## [0.5.0] - 2026-12-12
Recruiting, Careers and Onboarding: a public careers page, a hiring pipeline with private
scorecards and offers, a hire in one transaction, and checklists for everyone joining or leaving.

### Added
- A public careers page: the open jobs, each with its description and an application form that
  takes a PDF or Word resume. The form needs no account. It is limited per client address, per
  job and per email address (`429` with `Retry-After`), a hidden field catches simple bots, and a
  bot or a repeat application gets exactly the answer a new one gets. With `CAREERS_SANDBOX` on,
  the default, it accepts only addresses at the reserved example domains, and both pages say the
  company is a demo.
- Job openings from draft to closed: a hiring manager or HR drafts one, HR approves it in the
  inbox (another HR user decides HR's own), and it is then open, on hold or closed, filled or
  not; closing can reject the candidates left. A manager reads every approved opening and their
  own drafts.
- Candidates and applications: one candidate per email address, applications from the careers
  page, a referral, sourcing or an agency, and a pipeline from Applied through Screening,
  Interview and Offer to Hired, or Rejected or Withdrawn with a reason code. The API checks every
  move against one transition table and offers only the moves it allows, and a database trigger
  refuses any other change of stage. Every move is recorded with who made it.
- Hiring managers see only their own openings' candidates, and an interviewer only the
  applications they interview for; row-level security holds this beneath the API.
- Resumes: an upload is judged by its bytes (a PDF, or a Word document without macros), stored
  once per content in PostgreSQL, where only the system reads it after the caller's access was
  checked, and downloaded only as an attachment. Its text is read by a background job in a
  separate process with time, CPU and memory limits; encrypted, unreadable, image-only and slow
  files are a status, never an error.
- Interviews with a panel: the panel is notified, and the candidate's email carries an iCalendar
  invite (`METHOD:REQUEST`, `METHOD:CANCEL` when cancelled, its `SEQUENCE` rising with each
  change).
- Scorecards on five competencies with a recommendation: final once submitted, and hidden from a
  panelist, HR and admins included, until their own is in.
- Offers from templates: terms that default to the opening's, a letter written from a Markdown
  template with every value escaped, one live offer per application, a sent letter the database
  refuses to change, and acceptance, decline with a reason, or withdrawal. Pay never enters the
  audit log.
- The hire in one transaction, from an accepted offer: the employee, their user (no password
  yet), a pay revision from the offer's CTC, the private record with the candidate's email, the
  onboarding checklist, the application at Hired and the opening's count, or none of it. The same
  `Idempotency-Key` replays the answer, and two hires at once give one `201` and one `409`.
- Onboarding and offboarding checklists from templates (company-wide, by department, by
  employment type), with tasks for HR, IT, the manager and the person, each due a number of days
  from the joining or the last working day. A task's owner or HR completes it, and a daily job
  reminds owners of overdue tasks. An exit starts the leaver's checklist and is refused while the
  person is hiring manager of an unfinished opening; the night after the last working day, the
  job that ends the leaver's sign-in also completes their checklist's access task.
- Notifications and emails when an opening is asked for or decided, an application arrives, an
  interview is scheduled or cancelled, a scorecard is submitted, an offer is sent or decided,
  someone is hired, a checklist gives you tasks, and a task runs late. Candidates' emails go to
  the outbox; nothing is sent.
- Pages:
  - Recruiting: job openings with filters and the opening's drawer; a job's pipeline, moved by
    drag or with the keyboard; the candidate drawer with the profile and other applications, the
    resume's text, a timeline, interviews, scorecards and the offer; adding a candidate; the hire
    dialog.
  - Interviews: yours and everyone's, and an interview's page with your scorecard.
  - The careers pages, the onboarding board, a checklist's page and the template editor.
  - The job opening's card in the approvals inbox, with no pay on it.
- Decision record 016 (uploaded files: checked by content, kept in PostgreSQL, parsed in a
  separate process).

### Changed
- The seeded company gains recruiting (ten openings in every state, about 80 candidates with 95
  applications in every stage, interviews with scorecards, offers and the two offer templates,
  and generated resumes that each open with a line saying they are synthetic) and onboarding
  (templates, checklists for recent joiners with some tasks overdue, and offboarding for everyone
  on notice); `verve seed --if-empty` adds them to a company seeded by an earlier version.
- The approvals engine also decides job openings.
- Request bodies are limited before they are read: 6 MiB on upload routes and 1 MiB elsewhere at
  the API, and 6 MiB at the web app's proxy (`413 payload-too-large`).
- The payslip's tax explainer says how the year's income is projected: what was paid so far, and
  the months left at this month's pay.
- Navigation: Recruiting and Onboarding leave "Arriving next", and the site's header and footer
  link to Careers.
- The landing page lights the Recruiting and Onboarding tiles.
- `.env.example` documents `CAREERS_SANDBOX` and `COMPANY_NAME`.
- The `e2e` workflow runs two more journeys: the recruiting pipeline, and a careers application
  followed through interview, scorecard, offer and hire to the first onboarding task.

### Fixed
- A savepoint inside a block that runs as the system kept the transaction's row-level security
  settings only until it began: it fell back to the caller's role and cleared break-glass. It now
  leaves them as they are.
- A job whose worker stopped is put back in the queue due at the database's present time, so a
  worker takes it at once even when the API's clock runs ahead of the database's.

## [0.4.0] - 2026-12-11
Payroll, Performance and Announcements: payroll computed by a deterministic engine from cited
rules, with a four-eyes finalize and records the database refuses to change; payslips; reviews,
goals and a 9-box; and announcements for the whole company or part of it.

### Added
- Payroll rules as data: one YAML file per financial year (FY 2026-27 ships) with the provident
  fund ceilings by date, state insurance, professional tax for Karnataka, Maharashtra and
  Haryana, the new-regime income-tax slabs, rebate with marginal relief, surcharge and cess, a
  rounding rule for each component and the anomaly thresholds, each with its official source.
  The API and the worker refuse to start with an invalid file, `verve payroll check-rules` runs
  the same check, `GET /payroll/rules/{fy}` shows a file with its sources, and every run and
  payslip records the version of the rules it used.
- A pure payroll engine in decimal arithmetic: CTC split by salary structure for each pay
  revision in force during the month, loss of pay and proration by working days, provident fund
  (September 2026's change of ceiling split by days), state insurance with its contribution-period
  cover, professional tax by state, and the month's income tax from a projection of the year.
  Thirteen golden payslips worked out by hand match it to the paisa, line by line, and property
  tests check it on 1,000 random cases each.
- Salary structures (basic as a share of CTC, HRA as a share of basic, the employer's provident
  fund inside CTC, the special allowance as the balance), and pay revisions that HR creates with
  a structure.
- Payroll runs from draft to paid, where every step outside the transition table is refused.
  Computing is a background job with live progress over the event stream; a newer compute always
  wins over an older one, recomputing gives the same results, and a thousand people take under
  five seconds.
- Eight anomaly checks with severities, which HR accepts with a note. An open high anomaly blocks
  review, and a recompute keeps the acceptances whose numbers did not change.
- A four-eyes finalize through the approvals inbox: the finalizer is an HR user who neither asked
  for the latest compute nor submitted the run, which the API and a database CHECK both hold.
  Admins take no part in payroll.
- Final runs that never change: triggers refuse every insert, update and delete of a final run's
  payslips, lines, totals and anomalies, whoever sends it (`409 record-final`).
- Payslips with earnings, deductions, employer contributions, the year's tax projection and a
  snapshot of the person. People see their own once a run is final, HR sees all, and admins see
  one only through an audited break-glass read.
- Bank-account changes that HR approves in the inbox; only the masked number is stored.
- Performance: a grade ladder; half-year review cycles that create every review when they start;
  self and then manager reviews with ratings from 1 to 5; goals with key results whose progress
  is worked out when read; and a 9-box that managers fill for their reporting line and HR for
  everyone, audited, where nobody sees their own placement.
- Announcements: Markdown posts for everyone, departments or offices; drafts, scheduled posts
  that a job publishes every five minutes, one pinned post, notifications for important posts,
  and reactions shown as counts.
- Notifications and emails when a run is computed, waits for review or is decided, payslips are
  released, a bank-account change is asked for or decided, a review is submitted or completed,
  and an important post is published.
- Pages:
  - Payroll: runs with a state stepper, and a run's page with live progress, a sankey of where
    the money goes, department bars, an anomalies panel with bulk accept, the payslip table and a
    finalize dialog that explains the four-eyes rule.
  - Payslips: a donut of where the pay goes, the tax projection and a print view, with a
    break-glass prompt for admins.
  - Approval cards for payroll runs (finalized from the inbox) and bank-account changes, and a
    bank-account drawer on your own profile.
  - Performance: goals with key-result bars and check-ins, review forms, HR's cycle admin, and a
    9-box board where people are dragged, or moved with the keyboard.
  - Announcements: a pinned hero post, reactions and a Markdown composer with drafts and
    scheduling.
  - The Command Center's latest announcements, and grade fields that pick from the ladder.
- Decision record 012 (deterministic engines compute; a language model only explains).

### Changed
- The seeded company gains the default salary structure, a finalized payroll run for each month
  of the financial year before the anchor's, a pending bank-account change, the grade ladder, two
  review cycles with reviews, goals and 9-box placements, and announcements with reactions;
  `verve seed --if-empty` adds them to a company seeded by an earlier version.
- The approvals engine also decides payroll runs and bank-account changes. Their cards carry no
  money, because admins can list approvals.
- A job change between two ranked grades is recorded as a promotion or a demotion, and while the
  ladder has grades, people can only be given one of them.
- `.env.example` documents `PAYROLL_RULES_DIR`, an optional folder of rules files.
- The `e2e` workflow runs two more journeys: a month's payroll (Meera computes and submits it,
  Rohan finalizes it from the inbox, Priya reads the payslip) and the talent pages (a goal
  check-in, a reaction, a 9-box move with the keyboard, a draft post).
- The `e2e` workflow prints the Docker, Compose and Buildx versions before it starts the stack,
  so a failed run's log shows what ran.
- Navigation: Payslips and Payroll (for HR), Performance and Announcements leave "Arriving
  next", which keeps Recruiting and Vera.
- The landing page lights the Payroll, Performance and Announcements tiles. Recruiting, the MCP
  server, VerveBench and Vera stay outlined, as still being built.
- Unit tests wait up to five seconds for what a page shows after a request, so a busy machine no
  longer fails them.
- Every page loads about 3 KB less JavaScript: the error and not-found pages, which every page
  loads, use plain links instead of carrying their own copy of the router's link code.
- The logo inside the app no longer prefetches the public home page on every page load.
- Tests that time the code share one rule: a plain run must meet the budget, and a run under
  coverage or a debugger gets three times as long, so CI's coverage run can't fail on a slow
  runner.

### Fixed
- `make up` works on Docker Compose 2.x, because the worker has a real health check (its
  heartbeat) instead of a disabled one.
- The audit log's filters offered only the actions and kinds of record from 0.2.0. They now
  offer all 77 actions, grouped by topic, and all 23 kinds, and a test fails when the API records
  an action the filter does not offer. A person's timeline names every event it can show, such
  as a pay revision, a bank-account change or an HR leave adjustment.
- The performance pages tripped the content security policy: the first time Zod parsed an
  object, it checked whether it may use `eval`, which the policy forbids. Zod now runs
  without that check (`src/lib/zod.ts`), and lint keeps every import going through it.
- The goals and 9-box pages skipped a heading level. Their goals, people and cells are now
  headed at level 2, under the page's title.
- Opened directly while the server was busy, the 9-box could stay on its loading outline until
  someone clicked in it. Its board sat inside a section that waits for the session cookie, and
  React can leave a section that arrives late without running its code. Pages whose working
  part runs in the browser (approvals, payroll and a run, the audit log, users and roles, the
  9-box) now put that part straight into the page, and it checks the viewer's role itself.
- A killed integration test run left its PostgreSQL and Redis containers running. The
  testcontainers reaper now mounts the Docker socket as the daemon sees it, and the test kit
  waits for the reaper to acknowledge the session before it starts a container (on Docker
  Desktop the first connection to the reaper could be lost), so it removes them within seconds,
  on Docker Desktop too.
- The hash an `Idempotency-Key` stores of its request was a plain SHA-256 of the body, so for a
  bank-account change, whose reason and last four digits are stored anyway, anyone with a copy
  of the database could find the full number by trying every middle digit. It is now an HMAC
  keyed with a secret derived from the app's JWT secret.
- HR and admins could read their own 9-box placement in the audit log. A restrictive policy now
  hides the 9-box events about the reader, and the chain check runs as the system so it still
  sees every event.

## [0.3.0] - 2026-12-10
Time, Leave and Approvals: attendance, leave balances kept in a ledger the database guards, one
approval engine with impact briefs, background jobs and realtime notifications.

### Added
- `verve worker`, a background worker in the compose stack: a PostgreSQL job queue
  (procrastinate) runs event consumers and periodic jobs, with retries, a sweep that requeues
  jobs whose worker stopped, and an admin view of failed jobs with an audited retry.
- A transactional outbox: services record events in the same transaction as their change, and a
  relay (woken by `NOTIFY`, with a 5-second sweep) hands them to idempotent consumers, so each
  notification and email is created once, even after a crash.
- In-app notifications with an unread count, read marks and per-kind email preferences; a
  server-sent event stream, `/api/v1/stream`, that pushes new notifications to every open tab
  through Redis pub/sub or PostgreSQL `LISTEN`/`NOTIFY`; and a mock email outbox that admins can
  read (nothing is sent).
- Attendance: clock in and out from the office or home, half days under four hours, a month view
  and a team board, corrections that go through an approval, and a nightly job that closes
  forgotten punches. Holidays per office for 2026 and 2027.
- Leave: leave types managed by HR; balances computed from an insert-only ledger (monthly or
  upfront accrual, prorated for joiners, a year-end expiry above the carry-forward cap, HR
  adjustments); requests by the half day with a live preview of the working days, the balance
  and who else is out; cancelling, and withdrawing the rest of leave that has started; an
  exclusion constraint that refuses overlapping leave even for requests sent at the same moment;
  and a public "who is out" view that never shows the leave type, reason or balance.
- Approvals: one engine for leave and attendance corrections that picks the manager, the
  manager's manager or HR (never the person who asked), decisions with `If-Match`, bulk
  decisions, a 48-hour due date with daily reminders, and an impact brief for each leave request.
- `/health/ready` reports the worker as `jobs`: a heartbeat within the last minute, else
  `degraded`, never down.
- Pages: Attendance (a clock card with a ring of today's worked time, a month heatmap you can
  move through with the keyboard, corrections in a drawer) and a team board; Leave (balance
  rings, an apply drawer whose range picker greys weekends and holidays, half days and a live
  preview, and your requests with cancel or withdraw) and a team calendar that shows only who is
  out; an Approvals inbox (a card stack with the impact brief, a stamp on each decision, notes,
  bulk approval, the A, R, J and K keys and a history tab); a notification bell and drawer; admin
  pages for the email outbox and failed jobs. The Command Center shows who is out today, your
  approvals and your balances, and HR and admins can choose any team on the board and calendar.
- Live updates in the browser: the web server's `/api/stream` relays the API's stream with the
  session's token, so tokens still never reach page scripts, and a small client reconnects with
  backoff and a heartbeat watchdog. A new notification refreshes the inbox, balances and who is
  out on any open page. The status page shows the background worker.
- The `e2e` workflow runs a third journey: a leave request approved in a second browser and seen
  by the person who asked without a reload.
- Property tests (1,000 random ledger histories, working days) and concurrency tests (20
  overlapping requests at once, two approvers at once, cancelling while the manager approves).
- Decision records 011 (job queue and transactional outbox) and 014 (server-sent events).

### Changed
- The seeded company gains leave types, holidays, balances, attendance and leave in every state;
  `verve seed --if-empty` adds them to a company seeded by an earlier version.
- `make dev` also runs the worker. `.env.example` documents `WORKER_CONCURRENCY` and
  `RUN_WORKER_IN_PROCESS`, and `DATABASE_URL_DIRECT` now also gives the API and the worker their
  direct connection.
- Navigation: "Time and leave" and "Approvals" leave "Arriving next". On phones the bottom bar
  holds Home, People, Attendance and Leave, and everything else is in the account menu.

### Fixed
- CLI tests compare plain text, so they no longer fail when CI forces coloured output.

## [0.2.0] - 2026-12-10
Identity and Org: sign-in, roles, row-level security, the organisation and a tamper-evident audit
log, explored through a seeded company of 150 fictional people.

### Added
- Sign-in with email and password (Argon2id, 15 to 128 characters) and, in the `dev`, `test` and
  `demo` profiles, a role picker with five demo people. Access tokens last 15 minutes; refresh
  tokens rotate on every use, and reuse after a 30-second grace period ends the session.
- Sign-in limits: 5 attempts a minute per client IP and an account lockout after 10 failures in
  an hour, with Redis counters that fall back to memory. The web server signs the client IP it
  forwards to the API.
- Four roles with a permission matrix, and PostgreSQL row-level security on every table, driven
  by a per-transaction context. The API refuses to start as a role that could bypass it.
- People, departments, offices, private records, pay history and job history; hiring, transfers
  and exits with effective dates; directory search (trigram and full text) with cursor
  pagination; an org tree kept in a closure table; `Idempotency-Key` on creates and `If-Match`
  on updates.
- A SHA-256 hash-chained audit log written in the same transaction as each change, with
  `/audit/verify`, an audit viewer and per-person timelines. Admins read pay only through a
  break-glass request that states a reason and is audited.
- User administration: roles, deactivation and ending sessions, with the last active admin
  protected.
- `verve seed`, a deterministic demo company (the same seed and anchor date give identical rows),
  run by the stack on an empty database; `make seed` rebuilds it and
  `make set-password EMAIL=...` sets a password from the command line.
- Web app: sign-in page, the Command Center, the people directory and mosaic, profiles, add and
  edit forms, the org chart, departments, the audit log viewer, users and roles, and a ⌘K
  command palette. Session tokens live in an encrypted httpOnly cookie, and writes need a CSRF
  header and a same-origin `Origin`.
- An `e2e` workflow that runs the browser journeys (sign-in, adding an employee) with
  accessibility checks against the full stack.
- Decision records 003 (row-level security), 008 (BFF session cookies) and 015 (one company per
  deployment).

### Changed
- `make up` and `make migrate` add any secret a newer version needs to an existing `.env`
  (`JWT_SECRET`, `BFF_SHARED_SECRET`, `SESSION_SECRET`) without changing existing values.
- `make dev` passes the web server its session settings.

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

[0.10.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/UtsavJain07/verve-agentic-hrms/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/UtsavJain07/verve-agentic-hrms/releases/tag/v0.1.0
