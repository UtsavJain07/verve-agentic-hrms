import "server-only";

/*
 * The web server's own settings, read from its environment. None of these
 * ever reach the browser: they are read only by route handlers, the request
 * proxy (src/proxy.ts) and server components.
 *
 *   API_BASE_URL        where the Verve API lives, such as http://api:8000
 *   SESSION_SECRET      seals the session cookie; at least 32 characters
 *   BFF_SHARED_SECRET   signs the browser's IP address for the API (optional)
 *   TRUSTED_PROXY_HOPS  how many proxies in front of this server append to
 *                       X-Forwarded-For (default 0: none, as in the local stack)
 */

type Environment = Readonly<Record<string, string | undefined>>;

/** Shorter secrets are refused: init-env.sh generates 64 hex characters. */
export const MIN_SESSION_SECRET_LENGTH = 32;

/** Thrown when SESSION_SECRET is missing or too short to seal anything safely. */
export class SessionSecretError extends Error {
  constructor() {
    super(`SESSION_SECRET must be set to at least ${MIN_SESSION_SECRET_LENGTH} characters.`);
    this.name = "SessionSecretError";
  }
}

/** The secret that seals session cookies. Throws SessionSecretError when it is unusable. */
export function readSessionSecret(environment: Environment = process.env): string {
  const secret = environment.SESSION_SECRET ?? "";
  if (secret.length < MIN_SESSION_SECRET_LENGTH) {
    throw new SessionSecretError();
  }
  return secret;
}

/**
 * The same secret, or null when it is unusable. For routes that still work
 * without sessions (the proxy serves the public status page, for example).
 */
export function readSessionSecretOrNull(environment: Environment = process.env): string | null {
  try {
    return readSessionSecret(environment);
  } catch {
    return null;
  }
}

/**
 * The key shared with the API for signing client IP addresses, or null when
 * it is not configured. Without it the BFF sends no client IP at all, and the
 * API falls back to the address it sees (this server's).
 */
export function readBffSharedSecret(environment: Environment = process.env): string | null {
  const secret = environment.BFF_SHARED_SECRET ?? "";
  return secret === "" ? null : secret;
}

/** More proxies than this in front of one site is a configuration mistake, not a setup. */
export const MAX_TRUSTED_PROXY_HOPS = 5;

/**
 * How many proxies in front of this server append the address they saw to
 * X-Forwarded-For (TRUSTED_PROXY_HOPS). Anything that is not a whole number
 * counts as 0, the safe default: with no trusted proxy, no forwarded address
 * can be believed.
 */
export function readTrustedProxyHops(environment: Environment = process.env): number {
  const raw = environment.TRUSTED_PROXY_HOPS?.trim() ?? "";
  if (!/^\d+$/.test(raw)) {
    return 0;
  }
  return Math.min(Number(raw), MAX_TRUSTED_PROXY_HOPS);
}
