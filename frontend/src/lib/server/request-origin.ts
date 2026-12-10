import "server-only";

/*
 * What the browser sees as this site's address. Behind a hosting proxy the
 * server's own URL can differ from it (an internal port, plain http inside
 * the network), so the X-Forwarded-Proto/-Host headers that proxies and the
 * Next.js server set win over the raw request URL.
 */

const LOOPBACK_HOSTNAMES = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** The first entry of a comma-separated header, trimmed; null when absent or empty. */
function firstEntry(value: string | null): string | null {
  const first = value?.split(",")[0]?.trim();
  return first ? first : null;
}

/** The origin the browser used, such as "https://verve.example.com" or "http://localhost:3000". */
export function requestOrigin(request: Request): string {
  const url = new URL(request.url);
  const protocol = firstEntry(request.headers.get("x-forwarded-proto")) ?? url.protocol.replace(/:$/, "");
  const host = firstEntry(request.headers.get("x-forwarded-host")) ?? request.headers.get("host") ?? url.host;
  return `${protocol}://${host}`;
}

/**
 * Plain http on this machine (local development and the local compose
 * stack). It is the only place cookies may go without the Secure flag:
 * browsers refuse Secure cookies over plain http on any other host.
 */
export function isLocalHttp(request: Request): boolean {
  const origin = new URL(requestOrigin(request));
  return origin.protocol === "http:" && LOOPBACK_HOSTNAMES.has(origin.hostname);
}
