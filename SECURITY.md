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
These controls exist today; later releases add authentication, row-level security policies,
access tokens and AI guardrails, and this list grows with them.
- **Secrets** come only from environment variables. `.env` files are never committed,
  `.env.example` documents every variable without values, and gitleaks scans for secrets in
  pre-commit hooks, including Verve's own token format.
- **Least-privilege database roles.** The API runs as a role that is not a superuser, cannot
  bypass row-level security and owns no tables; readiness fails if it can. Schema changes run as a
  separate owner role, and creating roles needs an admin connection that the API never holds.
- **Errors never leak internals.** Every error is an RFC 9457 problem document; unexpected
  failures return a generic message with a request id, and the details go only to the logs.
- **Logs are redacted.** Passwords, tokens, connection-string credentials and email addresses
  are masked before a log line is written.
- **Security headers** on the API and the web app: a restrictive content security policy, no
  framing, `nosniff`, a strict referrer policy and HSTS where served over HTTPS.
- **The browser never calls the API directly.** It talks to same-origin route handlers in the web
  app, which forward a small allowlist of headers and never forward cookies.
- **Supply chain.** Locked dependencies (`uv.lock`, `pnpm-lock.yaml`), GitHub Actions pinned to
  commit hashes, least-privilege workflow permissions, and non-root container images.
