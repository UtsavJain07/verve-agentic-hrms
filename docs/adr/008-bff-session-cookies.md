# ADR 008: A backend-for-frontend with httpOnly session cookies

- Status: accepted
- Date: 2026-12-10

## Context
The API issues a short-lived access token and a long-lived refresh token. Where the browser keeps
them decides what a cross-site scripting bug can steal: anything JavaScript can read, an injected
script can read too.

## Decision
- The browser never sees a token. The Next.js server's route handlers (the backend-for-frontend,
  BFF) log in on the user's behalf and keep both tokens in one sealed cookie (AES-256-GCM),
  marked `HttpOnly`, `Secure` (except on plain-HTTP `localhost`) and `SameSite=Lax`.
- Every API call goes through the BFF's proxy, which adds the access token as a `Bearer` header.
  When the API answers 401 the proxy refreshes once and retries; refreshes are single-flight per
  server instance, so several tabs don't race to rotate the same token.
- Requests that change state must carry a custom `X-Verve-CSRF` header and come from the same
  origin; a form posted from another site can do neither.
- The BFF tells the API the visitor's IP in `X-Verve-Client-IP`, signed with an HMAC on a shared
  secret. The API uses that IP for rate limits only when the signature verifies.
- Refresh tokens rotate on every use. A token presented again within 30 seconds of its rotation
  returns the same successor, which the API derives with a keyed HMAC, so parallel requests don't
  sign the user out. Any later reuse revokes the whole token family.

## Consequences
- A script injected into a page can't read or exfiltrate a session.
- The web server is stateful only in its cookie; any instance can serve any request.
- Calls from other origins need their own credentials (the MCP server uses personal access
  tokens), because the session cookie never leaves the site.

## Alternatives considered
- **Tokens in `localStorage`**: simple, but readable by any script on the page.
- **A server-side session store**: also safe, but adds a store to run and to scale.
