import "server-only";

import { createHmac } from "node:crypto";
import { isIP } from "node:net";

import { readTrustedProxyHops } from "./config";

/*
 * Telling the API who the browser is.
 *
 * Every API call comes from this server, so the API would otherwise see one
 * address for every visitor, and its per-address sign-in limits would lump
 * them all together. The BFF therefore passes the browser's address along in
 * X-Verve-Client-IP and signs it, so the API can tell it came from us:
 *
 *   X-Verve-Client-IP:           203.0.113.7
 *   X-Verve-Client-IP-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256>
 *
 * The HMAC key is BFF_SHARED_SECRET (its UTF-8 bytes) and the message is
 * "<ip>|<t>" in UTF-8. The API recomputes it and accepts it for 60 seconds
 * either side of its own clock; anything else makes it ignore the header.
 *
 * Where the address comes from: each proxy in front of this server appends the
 * address it saw to X-Forwarded-For, and everything to the left of that came
 * from the client, who can write anything there. So with TRUSTED_PROXY_HOPS
 * proxies in front, the browser's address is the entry the outermost of them
 * added, counted from the right. With none (the local stack), no forwarded
 * address can be believed, so none is sent, and the API counts sign-in
 * attempts against this server's own address.
 */

export const CLIENT_IP_HEADER = "x-verve-client-ip";
export const CLIENT_IP_SIGNATURE_HEADER = "x-verve-client-ip-signature";

/** Request headers to read from: a route handler's Headers, or a page's read-only ones. */
type IncomingHeaders = Pick<Headers, "get">;

/**
 * The browser's address as the outermost trusted proxy saw it, or null when
 * there is no trusted proxy or no valid address where it should be.
 */
export function clientIpFrom(headers: IncomingHeaders, trustedProxyHops: number): string | null {
  if (trustedProxyHops < 1) {
    return null;
  }
  const entries = (headers.get("x-forwarded-for") ?? "")
    .split(",")
    .map((entry) => entry.trim())
    .filter((entry) => entry !== "");
  const candidate = entries[entries.length - trustedProxyHops] ?? "";
  // Ports, brackets or junk would make the API reject the header anyway; send nothing instead.
  return isIP(candidate) === 0 ? null : candidate;
}

/** The signature header value for `ip` at `unixSeconds`. */
export function signClientIp(ip: string, secret: string, unixSeconds: number): string {
  const mac = createHmac("sha256", Buffer.from(secret, "utf8"))
    .update(`${ip}|${unixSeconds}`, "utf8")
    .digest("hex");
  return `t=${unixSeconds},v1=${mac}`;
}

/**
 * The two headers to add to an API call, or none when the address is unknown
 * or no shared secret is configured. A half-signed header is never sent.
 */
export function clientIpHeaders(
  incoming: IncomingHeaders,
  secret: string | null,
  now: number = Date.now(),
  trustedProxyHops: number = readTrustedProxyHops(),
): Record<string, string> {
  const ip = clientIpFrom(incoming, trustedProxyHops);
  if (ip === null || secret === null) {
    return {};
  }
  return {
    [CLIENT_IP_HEADER]: ip,
    [CLIENT_IP_SIGNATURE_HEADER]: signClientIp(ip, secret, Math.floor(now / 1000)),
  };
}
