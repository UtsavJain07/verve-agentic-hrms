import createClient, { type Middleware } from "openapi-fetch";

import type { paths } from "./schema";

/** Methods that change something; the BFF refuses them without this header (its CSRF check). */
const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

const csrfHeader: Middleware = {
  onRequest({ request }) {
    if (MUTATING_METHODS.has(request.method)) {
      request.headers.set("x-verve-csrf", "1");
    }
    return request;
  },
};

/**
 * Typed client for the Verve API. Requests go to this web app's own proxy
 * (/api/proxy), which adds the signed-in person's credentials and forwards
 * them to the API server; the browser never talks to the API directly and
 * never holds a token. Paths and response types come from schema.d.ts,
 * generated from openapi.json with `pnpm gen-api`.
 */
export const api = createClient<paths>({ baseUrl: "/api/proxy" });
api.use(csrfHeader);

export type ApiClient = typeof api;
