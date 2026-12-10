import createClient from "openapi-fetch";

import type { paths } from "./schema";

/**
 * Typed client for the Verve API. Requests go to this web app's own proxy
 * (/api/proxy), which forwards them to the API server; the browser never
 * talks to the API directly. Paths and response types come from schema.d.ts,
 * generated from openapi.json with `pnpm gen-api`.
 */
export const api = createClient<paths>({ baseUrl: "/api/proxy" });

export type ApiClient = typeof api;
