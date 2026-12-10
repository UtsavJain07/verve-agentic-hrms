# ADR 010: Next.js with TypeScript, with a backend-for-frontend

- Status: accepted
- Date: 2026-12-10

## Context
The web app is rich and interactive (streaming copilot answers, approval cards, live dashboards,
an animated landing page) and must keep sessions safe. Tokens stored in browser storage can be
stolen by any script that runs on the page. Types should also flow from the API to the user
interface, so that a change to an API response breaks the build instead of a page.

## Decision
Build the web app with Next.js 16 (App Router), React 19 and strict TypeScript.
- Server components render shells and first paint; client components handle interaction.
- Next.js route handlers act as a **backend-for-frontend**: the browser only makes same-origin
  requests, and the handlers call the API on the server side (`/api/proxy/*`). From the next
  release, they also hold the session in httpOnly cookies, so page scripts never see a token.
- The API's OpenAPI schema is turned into TypeScript types (`openapi-typescript`) and a typed
  client (`openapi-fetch`). CI fails if the committed client differs from a fresh export.

## Consequences
- XSS can't read session tokens, and the API never has to accept cross-site requests.
- Types run end to end: API schema, generated client, pages.
- Every API call takes one extra server-side hop through the route handlers; streaming responses
  must be passed through rather than buffered.
- The web app has a server component that has to be deployed and kept healthy, not just static
  files.

## Alternatives considered
- **A Vite single-page app calling the API directly**: simpler hosting, but tokens would live in
  browser storage or need cross-site cookies, and server rendering would be lost.
- **Server-rendered templates in the API**: one deployable, but a poor fit for the streaming,
  animation-heavy interface Verve needs.
