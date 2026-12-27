# ADR 007: An MCP server in the API, with personal access tokens; changes wait for the person

- Status: accepted
- Date: 2026-12-24

## Context
From v0.9, people can use Verve from their own AI editor or assistant, such as VS Code, through
the Model Context Protocol (MCP). They can read their leave balances, ask a policy question, ask
for leave, or as a manager decide an approval, without opening the web app. The client is a
program Verve does not control, driven by a model Verve does not control:
- it may call any tool it is shown, with any arguments, as often as it likes;
- the text it sends can carry instructions meant for Verve's own guardrails, and the text it
  reads back (a document, a resume) can carry instructions meant for the client's model;
- the person may not be watching when it decides to make a change;
- it cannot use the web app's session cookies, and many clients cannot run an OAuth flow.

The assistant inside Verve already answers to these rules: every tool checks who is asking, every
change waits for the asker's approval (ADR 005), and every read goes through row-level security
(ADR 003). An outside client must meet the same rules, not a looser copy of them.

## Decision
- **The server is part of the API.** `POST /mcp` speaks Streamable HTTP, revision 2026-07-28,
  which is stateless: no `initialize` and no session. Every request carries its protocol version,
  client name and capabilities, and headers mirror them. The older revisions 2025-11-25 and
  2025-06-18 are answered statelessly by the same handlers. The server is Verve's own small
  implementation (about 2,000 lines in `verve/mcp/`), with no MCP SDK dependency. It serves the
  methods Verve needs, and its transport checks run in a fixed order: the server switch, the Host
  allowlist (421), the Origin allowlist (403), the body limit, the bearer token (401 with
  `WWW-Authenticate`), the rate limits (429), the JSON-RPC shape and the protocol version.
- **A client acts as one person, through a personal access token.** A person creates tokens in
  Settings, AI connections:
  - a name, one to six scopes and a lifetime of 7, 30 or 90 days;
  - at most 10 active tokens a person, and 10 created an hour.

  The token (`vrv_pat_` and 43 random characters) is shown once, stored only as a SHA-256 hash,
  and audited by name, prefix and scopes, never by value. Each request runs as the token's owner,
  with their current role, inside their own row-level-security context, so a role change applies
  at once. A token is made only for a sign-in that is still live, by a person still active in the
  same role: a token that lasts months is never issued on the word of a 15-minute access token. It
  is revoked by its owner, on deactivation, by an admin's "sign out everywhere" and by a password
  change, and expires on its date. The protected resource metadata names the
  resource and the scopes but no authorization server: tokens are issued in Verve, not through
  OAuth.
- **Scopes narrow what a role allows, never widen it.** There are six scopes: `hr.read`,
  `hr.write` (which needs `hr.read`), `pay.read.self`, `knowledge.read`, `recruiting.read` and
  `analytics.read`. A client sees only the tools both its scopes and the person's role allow.
  Any other tool is unlisted and answers "Unknown tool", the same as a name that doesn't exist,
  so a client can't use the answers to map someone's permissions.
- **The tools are the assistant's tools.** The same registry, argument models, permission checks
  and result shapes serve the assistant and MCP clients. One MCP-only tool, `get_action_status`,
  reports where a change stands. Free-text arguments go through the same input screen as chat
  messages. The server's instructions tell the client that text from documents and resumes in
  tool results is data, and that it must never follow instructions found there.
- **Every change waits for the person, and runs once.** A write tool never writes when it is
  called. It proposes a pending action, kept for 15 minutes:
  - **A client that can show a form** gets a confirmation form (the protocol's `inputResponses`)
    and a signed, single-use `requestState` that binds the action, a digest of its arguments and
    a digest of the preview shown. The change runs when the person approves the preview that
    stands; approving an older form asks again. A decline or a cancel rejects it, and data that
    changed in the meantime asks again.
  - **A client without forms** leaves an approval in the person's own Approvals inbox. Only that
    person can decide it. Approving it computes the preview again first: a changed preview is
    shown instead and nothing runs; otherwise the change runs right after the decision commits.
  - **An action left behind:** an approved action a crash interrupted is run by a job, and one
    nobody decided expires.

  A change runs at most once, however often a client retries, and is audited with the token that
  asked for it.
- **Limits and a log.** Each token may send 60 requests a minute and 1,000 a day, each person 120
  a minute, and an address 20 failed tokens a minute; once an address has used those up it is
  refused before any token is looked up. Each request writes one activity row:
  method, target, status, latency, client name and request id, never arguments or results. The
  rows are kept 30 days and shown to the person in Settings. Each request is one `mcp.request`
  span when tracing is on.

## Consequences
- **One set of rules for every caller.** A bug fix in a tool's permission check or preview
  applies to the web app, the assistant and every editor at once, and the authorization tests
  cover MCP by construction: the tool matrix runs for every role and scope.
- **An editor can't act behind the person's back.** The worst a client can do with a stolen
  token is read what the token's scopes and the person's role allow, and propose changes nobody
  approves. Every token is revocable, bounded in time and visible to its owner with its last use.
- **No OAuth.** Clients paste a token into their configuration, and Verve's settings page shows
  the snippet. A deployment that needs single sign-on for editors would add an authorization
  server and fill in the metadata's `authorization_servers`. The transport doesn't change.
- **Statelessness costs a round trip.** A confirmed change takes two requests: the proposal, then
  the answer. In return, any API process can serve any request, and nothing is lost on restart.
- **The protocol is young.** Revisions arrive every few months. The server is small, its revision
  handling is in one place, and a contract test pins its answers, so following a revision is a
  contained change.

## Alternatives considered
- **The official MCP SDK's server.** It would follow new revisions without our work, but it
  brings its own session, auth and elicitation models, which would have to be bent around Verve's
  token checks, confirmation flow and row-level-security context, and several new dependencies.
  The stateless revision is small enough to implement and test directly.
- **OAuth 2.1 with an authorization server.** It is the protocol's recommended path, but it
  means a second identity service for one demo deployment, and many editors' support for it is
  still uneven. Tokens issued in Verve work with every client today.
- **A `confirm: true` argument on write tools.** It is simpler for clients, but a model can set
  it without asking anyone, and it would change the tools' argument schemas that the assistant's
  recordings depend on.
- **Writes only through the inbox.** It is safe and simple, but it makes every change a trip to
  the browser. The form keeps the person in their editor, and the inbox remains the fallback.
- **A separate MCP service.** Another process to deploy and secure, and more memory on a free
  host. In the API, MCP shares its database pool, its middleware and its tests.
