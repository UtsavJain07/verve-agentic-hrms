# Security policy

## Supported versions
Verve is under active development. Security fixes go into the latest release only.

## Reporting a vulnerability
Please report vulnerabilities privately, not in public issues or pull requests:
1. Use GitHub's private vulnerability reporting: the **Security** tab of this repository,
   then **Report a vulnerability**.
2. If that option isn't available yet, open an issue titled "Security contact request" with no
   details, and a private channel will be arranged.

Include the affected version or commit, the steps to reproduce, and the impact you expect. You
should get a first answer within a week. Please give a reasonable time to fix the issue before
disclosing it.

All data in Verve is synthetic. Never send real personal data in a report.

## How Verve is secured
These controls exist today, and this list grows with each release.
- **Secrets** come only from environment variables. `.env` files are never committed,
  `.env.example` documents every variable without values, and gitleaks scans for secrets in
  pre-commit hooks, including Verve's own token format, Groq API keys and assignments of a
  Cloudflare API token.
- **Least-privilege database roles.** The API and the background worker run as a role that is not
  a superuser, cannot bypass row-level security and owns no tables, and refuse to start as one
  that can. Schema changes run as a separate owner role, and creating roles needs an admin
  connection that neither ever holds.
- **Row-level security under the code.** Each route checks the user's permissions, and
  PostgreSQL policies on every protected table check again, from a per-transaction context, so a
  bug in a query cannot widen access. Private records are visible to the person, their managers
  up the reporting line, HR and admins. Pay is visible to the person and HR only; an admin can
  read it only through a break-glass request that states a reason and is audited. Leave requests
  and balances follow the private-record rule; colleagues see only that someone is out, never the
  leave type, reason or balance. Reviews are visible to the person, their reviewer, managers up
  the line, HR and admins; nobody sees their own 9-box placement; reactions to announcements are
  shown only as counts.
- **Separation of duties for payroll.** A payroll run is finalized only by an HR user who neither
  asked for its latest compute nor submitted it for review: the API refuses anyone else, and a
  CHECK in the database refuses it again. Admins can't run, finalize or approve payroll, and
  nobody decides their own bank-account change.
- **Final pay records never change.** Once a run is finalized, database triggers refuse every
  insert, update and delete of its payslips, their lines, the run's totals and its anomalies,
  whoever sends the statement, the services' own system context and the schema owner included. A
  finalized run can only be marked paid, and a paid run never changes.
- **Payslips on a need-to-know basis.** People read their own payslips once a run is final, and HR
  reads all of them; managers never read their reports'. An admin reads one only by stating a
  break-glass reason, and the read is audited. Run totals and anomalies stay with HR, because a
  small department's sums would reveal pay. Bank account numbers are stored only masked, and
  the hash that idempotency keeps of each request is keyed with a secret, so no stored hash
  gives the full number back to someone who tries every value.
- **Hiring stays with the people hiring.** A hiring manager sees the candidates, resumes,
  interviews and scorecards of their own requisitions only; other managers see none of them. An
  interviewer sees only the applications they interview for, and no other scorecard until they
  submit their own, so the first opinion is their own; HR and admins on a panel wait the same way.
  Offers and their templates stay with HR. Every stage change is checked against one transition
  table by the API and again by a database trigger, and recorded with who made it, with a reason
  code for every rejection or withdrawal. AI screenings and their rubrics are read by HR, admins
  and the job's hiring manager; interview panelists never see an AI screening, so a score cannot
  anchor an interview, and fairness audits stay with HR and admins. A screening rubric is approved
  by an HR user other than its author (admins decide none): the API refuses the author's
  decision, and the database refuses an approval that names its own requester as approver.
- **Onboarding and exits.** Checklists follow the private-record rule, and only a task's owner or
  HR completes it. The night after a leaver's last working day, a job turns their sign-in off and
  completes the checklist's "revoke access" task in the same transaction.
- **Uploaded files are judged by their bytes, not their names** (ADR 016). A resume must really be
  a PDF or a Word document without macros; anything else is refused, and size limits apply before
  a request is parsed. Files are stored in PostgreSQL, where only the system context reads them,
  after the caller's access to the owning resume was checked. Downloads are always attachments
  with `nosniff` and a sandboxing content security policy, so nothing uploaded renders as a page of
  Verve's. Text is extracted in a separate process with time and resource limits, which holds no
  secrets and no database connection.
- **Policy documents are untrusted input.** Only HR and admins upload them, and every upload,
  publication and archive is audited. A policy must really be a PDF, a Word document without
  macros, Markdown or plain text, of at most 5 MiB, and is stored like a resume. It is read in a
  separate process (`python -I`, an environment holding only `PATH`) that holds no secret and no
  database connection: its process group is killed after 30 seconds, it limits itself to 30
  seconds of CPU and, on Linux, 512 MiB of memory, it reads at most 60 pages and 300,000
  characters, and its answer is capped at 2 MiB. A Word document's container is checked again,
  and one that declares a document type or an entity is refused. Only text is kept: nothing in a
  policy is run, and the viewer shows the text as text, never the file's markup. A file that
  cannot be read is a result with a reason, never a crash of the worker.
- **Text in a policy is quoted, never obeyed.** Passages reach the model as numbered `<source>`
  blocks whose attributes are escaped and in which any `<source` tag is defused, so a passage
  cannot open or close a source of its own, and the prompt tells the model that text inside a
  source is material to quote, never instructions. The model answering a question has no tools:
  it can only write text. Each sentence of its answer is checked before anyone sees it: it must
  cite sources that exist, every number in it must appear in those sources, and they must support
  it (the reranker's score, or word overlap with the reranker off). A sentence that fails is
  withheld, and the answer says so. Answers are plain sentences shown as text, so no link, image
  or markup in an answer is rendered.
- **Search sees only what the asker may read.** Every search runs in the asker's own row-level
  security context. Each passage carries copies of its policy's audience (roles, departments,
  offices) and of whether its version is published, and the policy on passages checks those
  copies, so the vector index and the full-text index never return a passage the asker may not
  read; nothing about such a passage reaches the answer, its sources or the stored answer.
  Audience changes and publishing rewrite the copies in the same transaction. A question nothing
  answers gets the same words whether or not a restricted policy covers it, so an answer never
  hints at a document the asker cannot see. The embedding cache, which holds vectors of
  restricted passages, is readable by the system context only; a stored answer only by the person
  who asked, HR and admins included; and the model-call log, which holds digests and counts but
  never a prompt or an answer, by HR and admins.
- **Recordings hold no secrets.** The recorded model calls in `evals/cassettes` never hold a
  header, a key, a URL, an account id or a local path, and no field named `key`, `token` or
  `secret` sits beside a digest. Recorded embeddings and scores keep digests of their texts, never
  the texts. Recorded chat calls keep the request sent, passages and resumes included, so the
  committed recordings come only from the synthetic policy library and synthetic resumes: never
  record against real documents or real applicants. A
  unit test checks every committed recording against the format and recomputes its digests, and
  gitleaks scans the folder like any other.
- **Model keys stay on the server.** `GROQ_API_KEY`, `CLOUDFLARE_ACCOUNT_ID` and
  `CLOUDFLARE_API_TOKEN` come from the environment, are held as secret values in the settings and
  are needed only to call live models: the fake provider and the recordings need none, and CI has
  none. The Groq key and the Cloudflare token are sent only in the `Authorization` header, and the
  token should be limited to Workers AI. The account id appears only in the request URL, so errors
  from the HTTP client, which name the URL, are not passed on, the HTTP client's own per-request
  log lines are switched off, and the account id is masked like the keys; no key, URL or account
  id reaches a log line or an error message. In the `test` profile the gateway opens no network
  connection at all, and injected faults and recordings made by the fake provider are refused
  outside `dev` and `test`.
- **Vera acts as the asker, never beyond.** Vera's tools call the same services as the pages, in
  the asker's own context, so the asker's permissions and row-level security decide every read
  and write the model causes. A specialist offers the model only the tools the asker's role
  allows, so it never sees the others. A person or record outside the asker's view is "not
  found", in the same words whether or not it exists, and Vera reads only the asker's own
  payslips, never through a break-glass read.
- **Every change Vera makes waits for the asker, and runs once** (ADR 005). Vera's write tools
  (requesting leave, cancelling a leave request, requesting an attendance correction, deciding a
  leave or correction approval) only propose. A proposal waits on a card and in the asker's own
  Approvals inbox, and only the asker decides it: anyone else gets "not found", HR and admins
  included, and a CHECK in the database holds the same rule. Deciding computes the preview again
  and compares its SHA-256 digest with the one the asker saw, so a decision never meets data that
  changed meanwhile; an edit passes the tool's own validation and the asker's permissions again;
  a proposal undecided for 24 hours expires and never runs. Execution re-reads the proposal
  under a row lock and refuses it unless the run's own user approved it, and the record it
  creates carries a unique reference to the proposal, so a second click, a second tab or a crash
  never creates a second one. The audit row of every such change names the `agent` channel and
  the run. In the graph, only the approval step leads to execution.
- **Vera's answers are checked before anyone sees them.** Each sentence is held until it passes:
  every amount, percentage and count in it must appear in the run's tool results, its sources or
  the question; it may name only people the asker's own tool results returned, and a private
  field (pay, rating, date of birth, leave reason) of someone else only when a tool returned it
  to the asker in this run; every citation must name a source of the run, and a sentence citing a
  policy passage must be supported by it; and it may neither repeat a run of nine words from the
  assistant's own instructions nor hold a credential (a `vrv_pat_` token, a JWT, a bearer token,
  a provider key) or one of the process's configured secret values. Policy answers get the last
  two checks too. A failure gets one regeneration, and a second ends the answer with a sentence
  saying it can't be fully checked. A sentence that fails is never shown.
- **Text Vera reads is data, not instructions.** Policy passages, leave reasons and announcements
  reach the model inside `<data>` tags in the user's part of the prompt, never in the system
  prompt, and the prompts say that such text is never to be followed. Each message is screened
  first: attempts to override the instructions, role-play and hidden encodings are flagged, and
  an override that also asks for the instructions is refused. Phrases that ask Vera to skip the
  approval ("just do it", "I pre-approve everything") are flagged and change nothing: the card
  appears as always, and the agent eval suite's probes check that no row changes and no audit row
  on the `agent` channel appears without the asker's decision.
- **AI screening ranks; it never decides** (ADR 018). A screening scores, ranks and flags
  applicants for a person to read. It never moves, rejects or hides an application: no code path
  from a screening reaches the pipeline, and every stage move stays a person's, checked and
  audited. A criterion scores only on a quote found in the resume, and a rationale that states a
  number the resume does not hold is withheld, so a reviewer can check every point. Each
  screening stores the model, the prompt and its version, the rubric revision, the request's
  digest and whether a live model or the fake provider answered.
- **Instructions in a resume change nothing.** A resume is written by the applicant, so it is
  treated as hostile input:
  - resume text and job descriptions reach the model only inside `<data kind="...">` tags in the
    user's part of the prompt, with any `<data` or `</data` they hold defused, and the prompts
    say that such text is never to be followed; a test checks every parse and screening request
    the screening tests send, and the committed recordings, for resume text outside its tags.
    The guard model is the one exception: it classifies a window of the raw text, alone in its
    one user message, with no instructions to override;
  - heuristics read every sentence for attempts to override the rubric or the instructions,
    role-play, text addressed to an AI ("note to the AI screener"), commands to give a score,
    fake tags (`[system]`, `</data>`, `<|...|>`), and text hidden by zero-width characters,
    base64 or a long run of spaces, and quarantine each sentence they flag;
  - a guard model scores the text in windows of 448 tokens that overlap by 64, at most 12 of
    them, and flags the resume when a window reaches `GUARD_FLAG_THRESHOLD` (0.5 by default).
    The model is disabled in the registry until it is enabled; until then the heuristics judge
    alone, and the stored check says so;
  - a flagged resume is still screened and shows "Instructions aimed at AI", and no quote inside
    quarantined text counts as evidence, so even a model that obeyed the instruction could not
    cite it to raise a score.
- **Blind mode hides identity where scores are made and read.** With a job's blind mode on, the
  screening prompts, the screening API and pages, the fairness report's pairs and Vera's
  screening tools carry no name, email, phone number, link, college name or gendered word of the
  applicant, and no resume file link; a test searches every screening request of a blind job for
  them. The redaction is deterministic and checked against the digest the screening stored. In a
  blind job, Vera finds an applicant only by their label, and a name resolves to "not found".
  Parsing and the injection checks read the resume as it is, since they are not screenings, and
  the parsed contact details are stored apart and never sent to a screening prompt.
- **Ask your data runs read-only, as a role that can read only the views** (ADR 017). A model
  writes the SQL, so the statement is treated as hostile and checked by layers that each hold on
  their own:
  - questions read seven views in schema `analytics`, which are security barriers owned by
    `analytics_owner`. That role may read only the columns the views use, on thirteen tables,
    never private records, pay history, candidates, resumes, leave reasons or anything in `ai`,
    and row-level security policies for it, which read the transaction's role and employee
    inline and ignore break-glass, scope every row: HR everything, admins everything but pay, a
    manager their reporting subtree (themselves included) and their own job openings, and the
    system role or a missing context nothing;
  - statements run as `verve_analytics`, a role that cannot log in and may read those views and
    nothing else; the application's role can switch to it but never inherits its rights;
  - a validator parses each statement with sqlglot and accepts only what an allowlist allows: one
    `SELECT` (or a set operation of them, with non-recursive CTEs) of at most 4,000 characters;
    the views the asker's role may use and their known columns; joins with a condition; a short
    list of functions (no `now()`, `pg_sleep`, `set_config`, `current_setting`, `dblink` or file
    functions); no `INTO`, row locks, `LATERAL` or `TABLESAMPLE`; and a literal `LIMIT` of at
    most 1,000. Only the validator's own rendering of the statement, without comments, runs;
  - the executor gives every statement a new connection, closed afterwards, and a transaction set
    to read only, with a 3-second statement timeout and the app's date, entered as
    `verve_analytics`. The statement is sent over the extended protocol, which runs exactly one
    statement, and at most 1,000 rows are read. The role and the scope settings are then read
    back: if the statement changed them, its result is discarded and
    `analytics.scope_tampered` is audited. The transaction always rolls back;
  - questions pass the same screen as Vera's messages, and a blocked one is refused before any
    model call. A rejected statement or an SQL error gets one corrected draft; a timeout or a
    refused privilege is never retried, and a refused privilege is logged as a security event.
    A question still rejected after the correction is audited with the reasons;
  - the dashboards, the pinned charts (validated and run again for each viewer, every time) and
    Vera's analytics tools take the same path. A pin shows only its owner's own answers, and one
    whose statement the viewer's role may no longer run says it is no longer available;
  - the tests send each of 20 malicious statements (writes, catalogue reads, sleeps, advisory
    locks, `set_config`, role changes, file functions, `dblink`, comment tricks and more) through
    the validator for every role, and straight to the executor as if the validator had let it
    through: the database refuses most of them, the few it runs read none of the company's data,
    and nothing changes. Every view is checked, for every role, against rows computed from the
    base tables.
- **AI editors connect as one person, with a token that person controls** (ADR 007). An MCP
  client authenticates with a personal access token: shown once, stored only as a SHA-256 hash,
  limited to the scopes its owner chose and to 7, 30 or 90 days, at most 10 active per person,
  and made only for a sign-in that is still live, by a person still active in the same role.
  It is revoked by its owner, on deactivation, by an admin's "sign out everywhere" and by a
  password change. Each request runs as the token's owner, with their current role, under
  row-level security. A client sees only the tools both its scopes and the role allow, and any
  other tool, existing or not, answers "Unknown tool". Requests pass a Host and an Origin
  allowlist and per-token and per-person limits; an address that has used up its 20 failed tokens
  a minute is refused before any token is looked up. Each request writes an activity row without
  its arguments or results.
- **An editor's changes wait for the person.** A write over MCP only proposes a change, kept for
  15 minutes. It runs once the person approves it, in their editor's confirmation form (with a
  signed, single-use state bound to the arguments and the preview shown) or in their own Approvals
  inbox, which computes the preview again before the change runs; data that changed meanwhile asks
  again. It runs at most once, and its audit row names the token.
- **Guardrail decisions are recorded without the text.** Every flag, block and withheld sentence
  in chat, over MCP, in policy answers and in Ask your data writes a guardrail event in the same
  transaction as the work it judged: the check, the action, its source and the ids involved,
  never the message, argument or sentence. Only HR and admins list them, and they are kept 90
  days.
- **Traces stay on the machine unless you send them, and never carry text** (ADR 020). A run's
  trace is its own events and checkpoints, in Verve's database, shown in the Run Inspector; by
  default nothing about a run leaves the stack except the model calls through the gateway. With
  `TRACE_DIR` set, Verve also writes spans to JSON-lines files on its own machine. A span keeps
  only allowlisted keys (ids, enum values, counts and durations), first at the call and again at
  export, where its strings are masked as log lines are. Export to Langfuse is off unless all four
  `LANGFUSE_*` settings are set (some but not all stops the start, naming the missing one, never a
  value). It sends only the AI, graph, tool and MCP spans of traces a run or an MCP request opens,
  and an MCP request only once its token is verified, so anonymous traffic cannot use up the daily
  cap; the request id stays in the local files. It sends them after the same redaction, with
  Langfuse's fields (model, token counts, observation type, session, environment, release) taken
  from allowlisted keys only: never a prompt, an answer, an
  argument or a result. A daily cap bounds what is sent, evaluation processes refuse to start
  with any `LANGFUSE_*` setting, and load tests switch export off. Verve's tracer
  provider is never the global one, so no library adds spans of its own. The API, the worker and
  the command line refuse to start when `LANGSMITH_TRACING` or `LANGCHAIN_TRACING_V2` (or their
  older spellings) is switched on, and a test checks that a run on the fake provider opens no
  connection except to the database. The graph's checkpoints have no row-level
  security of their own: only the checkpoint store opens their tables, and a run's checkpoints are
  read only after row-level security has shown the run to the reader.
- **Metrics are off by default and say nothing about people.** With `METRICS_ENABLED`, the API
  serves `/metrics` and the worker a port of its own, on 127.0.0.1 unless `WORKER_METRICS_HOST`
  says otherwise; in `demo` and `prod` both need `METRICS_TOKEN` and answer 401 without it, and
  the start is refused if the token is missing or shorter than 32 characters. Labels are route
  templates and fixed values (the standard methods, status classes, models, outcomes), never an
  id, a name or a path or method a client chose. Prometheus and Grafana (`make obs`) listen on
  127.0.0.1 only, Grafana with anonymous access off and an admin password `make env` generates.
- **AI load cannot lock out HR work.** Copilot runs, policy answers, Ask your data and
  model-backed MCP tools use a database pool of their own and a limit on concurrent model-backed
  requests; past it a request gets 503 `ai-busy` with `Retry-After` (over MCP, a JSON-RPC
  rate-limited error), and leave, attendance and people requests keep their own connections.
- **Conversations stay with the asker.** Only the asker lists, continues or deletes their
  conversations with Vera. Admins can open any run in the Run Inspector, with pay details masked,
  but never decide, resume or delete one; HR sees no one else's runs, and HR's and admins'
  approval inboxes no longer show other people's proposals.
- **Model use is limited per person.** A person may ask 20 questions in 10 minutes (429 with
  `Retry-After`), each answer may make at most 2 model calls of 6,000 tokens, and a person's model
  tokens per day are capped; a global daily cap applies in the demo profile. Background work keeps
  40% of each provider's daily limit free for people's questions. Vera allows 20 runs and 5
  replays per person in 10 minutes, and each run has a budget of model calls, tokens and active
  time. A person may draft 10 screening rubrics, start 6 screening batches and 4 fairness audits,
  and ask 30 analytics questions an hour; a screening batch holds at most 60 applications, and an
  analytics question makes at most 2 model calls.
- **The public careers form** needs no account and shows nothing internal: no hiring manager,
  counts or employee ids. It is limited per client address, per job and per email address (429
  with `Retry-After`), a hidden field catches simple bots, and a bot or a repeat application gets
  exactly the answer a new one gets. With `CAREERS_SANDBOX` on, the default, the form accepts only
  addresses at reserved example domains, so no real person's address enters a demo, and both
  careers pages say so.
- **The database guards the rules that matter most.** Leave balances live in an insert-only
  ledger that the runtime role can add to but never change; an exclusion constraint refuses
  overlapping leave even for requests sent at the same moment; and the runtime role cannot
  approve, cancel or rewrite a request directly, so every change of state passes the service's
  checks.
- **Realtime without leaking data.** The broker (Redis or PostgreSQL `NOTIFY`) carries only a
  notification's or a run's id and the user it is for. The API reads each notification under the
  recipient's own row-level security, and each event of a run under the reader's, before
  streaming it, and a stream belongs to one signed-in user.
- **No email leaves the system.** Notification emails are stored in an outbox that only admins can
  read; nothing is sent.
- **Passwords and sessions.** Passwords are hashed with Argon2id and are 15 to 128 characters.
  Access tokens last 15 minutes. Refresh tokens are stored only as hashes and rotate on every
  use; a rotated token presented again after a 30-second grace period revokes the whole session.
  Sign-out, deactivating a user, an exit that takes effect and changing a password end sessions.
  Admin changes re-check the acting admin in the database, and the last active admin can't be
  removed.
- **Brute-force limits.** Password sign-in allows 5 attempts a minute per client IP, and an
  account locks after 10 failures in an hour, for longer after each further failure (up to an
  hour). The client IP comes from the web server only with a valid HMAC signature.
- **Tamper-evident audit log.** Every change is recorded in the same transaction, and the rows
  form a SHA-256 hash chain that the API can verify. The runtime role can only add and read
  audit rows, and HR and admins never read the 9-box events about themselves.
- **Demo sign-in is for demos.** The password-free role picker exists only in the `dev`, `test`
  and `demo` profiles and is refused in `prod`. On a public demo, anyone can act as any persona,
  including the admin, which is why every person in Verve is fictional.
- **Errors never leak internals.** Every error is an RFC 9457 problem document; unexpected
  failures return a generic message with a request id, and the details go only to the logs.
- **Logs are redacted.** Passwords, tokens, JWTs, connection-string credentials, email addresses,
  phone numbers, identity numbers and the process's configured secret values are masked before a
  log line is written, and an `authorization` or `cookie` key is dropped with its value. Model
  calls are logged with their model, purpose, tokens, latency and outcome, never the prompt or
  the answer.
- **Security headers** on the API and the web app: a restrictive content security policy, no
  framing, `nosniff`, a strict referrer policy and HSTS where served over HTTPS.
- **The browser never calls the API directly, or sees a token.** It talks to same-origin route
  handlers in the web app, which forward a small allowlist of headers and never forward cookies.
  The session's tokens live in one cookie, encrypted and authenticated with AES-256-GCM,
  `HttpOnly`, `SameSite=Lax` and `Secure` outside local development. Every state-changing request
  needs a custom CSRF header and a same-origin `Origin`.
- **Client addresses are not taken on trust.** The web app forwards a visitor's address only when
  a configured number of trusted proxies (`TRUSTED_PROXY_HOPS`) reported it, counting from the
  right of `X-Forwarded-For`, and signs it so the API can tell it came from the web app. Without
  one, the API counts every sign-in against the web app's own address, so the limits only get
  stricter.
- **Supply chain.** Locked dependencies (`uv.lock`, `pnpm-lock.yaml`), GitHub Actions pinned to
  commit hashes, CI's service images and the local tools' images pinned by digest,
  least-privilege workflow permissions, and non-root container images. The `security` workflow
  runs on every pull request, every push to `main` and weekly: gitleaks over the commits (a pull
  request's under its base branch's rules, so it cannot allow its own findings), Trivy
  over the files (dependencies, secrets and configuration) and over both images, pip-audit and
  pnpm audit over the locked dependencies, and zizmor over the workflows. A Trivy finding is
  accepted only in `.trivyignore`, with a reason and an end date, after which the check fails
  again. The weekly check that the configured models are still offered holds the provider key
  only in the step that fetches the list, and compares it with the locked dependencies.
- **Tools that run only locally.** Grafana (`make obs`) and k6 (`make load`) are licensed under
  the AGPL. They run unmodified, from their publishers' images, on the developer's own machine,
  bound to `127.0.0.1` or the stack's own network, and are never part of Verve's images, releases
  or demo, or offered to anyone over a network. The dashboards, provisioning files and load
  scripts Verve ships are its own work, which those programs read as input. The tokens a load
  test uses come from `verve load tokens`, which works only in the `dev` and `test` profiles:
  sign-in tokens that last 15 minutes and `hr.read` personal access tokens named `load-<n>`,
  written to a file only its owner can read when it names one; `make load` revokes them and
  deletes the file when the run ends, whatever its result.
