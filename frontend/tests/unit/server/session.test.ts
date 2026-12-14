// @vitest-environment node
import { describe, expect, it } from "vitest";

import type { TokenPair } from "@/lib/api/types";
import { seal } from "@/lib/server/seal";
import { SESSION_COOKIE, isSessionAlive, needsRefresh, sessionFromTokenPair, unsealSession, type IssuedTokenPair } from "@/lib/server/session";
import { sessionCookieHeader } from "@/lib/server/session-cookie";

import { ACCESS_LIFETIME_SECONDS, NOW, REFRESH_LIFETIME_SECONDS, TEST_SESSION_SECRET, session, tokenPair } from "../../support/session";

/** An API clock frozen at the anchor date, 10:00 on 26 October 2026 in India: weeks before NOW. */
const FROZEN_API_NOW = Date.UTC(2026, 9, 26, 4, 30);
/** An API clock months ahead of this server's. */
const AHEAD_API_NOW = Date.UTC(2027, 5, 1, 4, 30);
const DAY_MS = 86_400_000;

/** The same pair as an API from before token lifetimes were added sends it. */
function withoutLifetimes(pair: TokenPair): IssuedTokenPair {
  const older: IssuedTokenPair = { ...pair };
  delete older.access_expires_in;
  delete older.refresh_expires_in;
  return older;
}

describe("a session's expiries", () => {
  it("count the lifetimes from this server's clock, so an API frozen weeks earlier keeps the session alive", () => {
    const pair = tokenPair("1", FROZEN_API_NOW);
    const frozen = sessionFromTokenPair(pair, NOW);

    expect(frozen.access.expiresAt).toBe(NOW + ACCESS_LIFETIME_SECONDS * 1000);
    expect(frozen.refresh.expiresAt).toBe(NOW + REFRESH_LIFETIME_SECONDS * 1000);
    expect(needsRefresh(frozen, NOW)).toBe(false);
    expect(isSessionAlive(frozen, NOW)).toBe(true);
    // By the API's own times, the session ended weeks ago.
    expect(Date.parse(pair.refresh_expires_at)).toBeLessThan(NOW);
  });

  it("never outlive their lifetimes when the API's clock runs ahead", () => {
    const ahead = sessionFromTokenPair(tokenPair("1", AHEAD_API_NOW), NOW);

    expect(needsRefresh(ahead, NOW + ACCESS_LIFETIME_SECONDS * 1000)).toBe(true);
    expect(isSessionAlive(ahead, NOW + 8 * DAY_MS)).toBe(false);
  });

  it("keep the cookie for the refresh token's lifetime, whatever date the API's clock reads", () => {
    const request = new Request("http://localhost:3000/api/auth/persona");

    for (const apiNow of [FROZEN_API_NOW, NOW, AHEAD_API_NOW]) {
      const header = sessionCookieHeader(sessionFromTokenPair(tokenPair("1", apiNow), NOW), TEST_SESSION_SECRET, request, NOW);
      expect(header).toContain(`Max-Age=${REFRESH_LIFETIME_SECONDS}`);
    }
  });

  it("fall back to the API's expiry times when it sends no lifetimes", () => {
    const older = sessionFromTokenPair(withoutLifetimes(tokenPair("1", NOW - 60_000)), NOW);

    expect(older.access.expiresAt).toBe(NOW - 60_000 + ACCESS_LIFETIME_SECONDS * 1000);
    expect(older.refresh.expiresAt).toBe(NOW - 60_000 + REFRESH_LIFETIME_SECONDS * 1000);
  });

  it.each([-1, Number.NaN, Number.POSITIVE_INFINITY])("fall back to the API's expiry time for a lifetime of %s seconds", (seconds) => {
    const pair = tokenPair("1", NOW, { access_expires_in: seconds, refresh_expires_in: seconds });
    const odd = sessionFromTokenPair(pair, NOW);

    expect(odd.access.expiresAt).toBe(Date.parse(pair.access_expires_at));
    expect(odd.refresh.expiresAt).toBe(Date.parse(pair.refresh_expires_at));
  });

  it("are kept in a cookie of the same shape as before lifetimes existed, so an older cookie lasts until it expires", () => {
    const { access, refresh, viewer } = session("old", NOW);
    const before = seal(
      { access: { value: access.value, expiresAt: NOW + 60_000 }, refresh: { value: refresh.value, expiresAt: NOW + DAY_MS }, viewer },
      TEST_SESSION_SECRET,
      SESSION_COOKIE,
    );
    const opened = unsealSession(before, TEST_SESSION_SECRET);

    expect(opened?.refresh.value).toBe("fake-refresh-old");
    expect(opened !== null && isSessionAlive(opened, NOW)).toBe(true);
    expect(opened !== null && isSessionAlive(opened, NOW + DAY_MS)).toBe(false);
  });
});
