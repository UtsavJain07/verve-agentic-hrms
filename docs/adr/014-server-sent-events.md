# ADR 014: Server-sent events for realtime updates

- Status: accepted
- Date: 2026-12-10

## Context
From v0.3 the server pushes to the browser: a manager's approvals inbox should light up the
moment someone applies for leave, and the requester should see the decision without reloading.
Later versions push the copilot's progress and document ingestion the same way. Every push goes
one way, server to browser; everything the browser does is an ordinary API request.

The browser never holds tokens (ADR 008): every request goes through the Next.js server, which
adds the access token from the sealed session cookie. A realtime channel has to fit that path,
and the reverse proxies of free hosting tiers.

## Decision
- **Server-sent events.** `GET /api/v1/stream` is one stream per signed-in user. It sends a
  `notification` event with ids and a short summary; the browser fetches anything more through
  the normal API, under the normal permission checks and row-level security.
- **The web server relays the stream.** Its `/api/stream` route checks the session cookie,
  refreshes the access token when needed, opens the upstream stream with the token and passes
  events through. It closes the upstream connection when the browser goes away.
- **A broker fans events out to every API process.** Redis pub/sub when Redis is configured,
  otherwise PostgreSQL `LISTEN/NOTIFY` on a direct connection, and an in-memory broker in tests.
  Messages carry ids and a type, well under the 8,000-byte `NOTIFY` limit.
- **Streams are short-lived on purpose.** A comment every 15 seconds keeps proxies from closing
  an idle connection, `retry: 3000` sets the reconnect delay, and the server ends each stream
  after 10 minutes. The browser reconnects through the web server, which checks and refreshes
  the session as for any other request.
- **Notifications are rows first.** The stream only signals that something is new; a client that
  reconnects re-reads its unread notifications, so nothing depends on catching a live event.

## Consequences
- Plain HTTP: it passes the web server, proxies and HTTP/2 without a protocol upgrade, and
  browsers reconnect on their own.
- Client actions stay normal requests, with their CSRF checks, idempotency keys and `If-Match`.
- Each open tab holds one connection to the web server and one to the API. That is fine at an HR
  system's scale, and the 10-minute limit clears out stale connections.
- On a host that caps how long a response may run, a stream just ends sooner and the browser
  reconnects.
- Copilot runs (v0.7) need exact resume: their events are stored with a sequence number, sent as
  the SSE id and resumed from `Last-Event-ID`.

## Alternatives considered
- **WebSockets**: two-way and slightly cheaper per message, but they need an upgrade through the
  web server and proxies, their own authentication handshake and their own reconnect logic, for
  traffic that only ever flows one way.
- **Polling**: either slow (long intervals) or wasteful (short ones), and an inbox that updates a
  minute late misses the point.
- **A hosted realtime service**: another account with free-tier limits, and the data would leave
  the stack.
