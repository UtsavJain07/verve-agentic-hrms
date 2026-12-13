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
These controls exist today; later releases add personal access tokens for AI clients and AI
guardrails, and this list grows with them.
- **Secrets** come only from environment variables. `.env` files are never committed,
  `.env.example` documents every variable without values, and gitleaks scans for secrets in
  pre-commit hooks, including Verve's own token format.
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
  code for every rejection or withdrawal.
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
  notification's id and its recipient. The API reads each notification under the recipient's own
  row-level security before streaming it, and a stream belongs to one signed-in user.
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
- **Logs are redacted.** Passwords, tokens, connection-string credentials and email addresses
  are masked before a log line is written.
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
  commit hashes, least-privilege workflow permissions, and non-root container images.
