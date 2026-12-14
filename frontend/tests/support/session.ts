import type { Me, TokenPair } from "@/lib/api/types";
import { SESSION_COOKIE, sealSession, sessionFromTokenPair, type Session } from "@/lib/server/session";

/* Obviously fake secrets and tokens for the session tests. None of them is used anywhere real. */

export const TEST_SESSION_SECRET = "test-session-secret-not-real-0123456789abcdef";
export const TEST_BFF_SECRET = "test-bff-secret";

/** A fixed "now" (2026-12-10T05:00:00Z), so expiries are predictable. */
export const NOW = Date.UTC(2026, 11, 10, 5, 0, 0);

export const ME: Me = {
  user_id: "0193a7c2-0000-7000-8000-000000000001",
  email: "priya.nair@example.com",
  role: "employee",
  permissions: ["directory.read", "leave.apply"],
  employee: {
    id: "0193a7c2-0000-7000-8000-0000000000e1",
    code: "EMP-1042",
    name: "Priya Nair",
    preferred_name: null,
    title: "Software Engineer",
    grade: "L3",
    department: { id: "0193a7c2-0000-7000-8000-0000000000d1", name: "Engineering", hue: 0 },
    location: { id: "0193a7c2-0000-7000-8000-0000000000c1", name: "Bengaluru HQ", city: "Bengaluru" },
    manager: { id: "0193a7c2-0000-7000-8000-0000000000e2", name: "Arjun Mehta", code: "EMP-1010" },
    status: "active",
    join_date: "2024-03-04",
    tile_color: "#e07a5f",
    skills: ["TypeScript"],
    work_email: "priya.nair@example.com",
  },
};

/** Token lifetimes, in seconds, as the API gives them. */
export const ACCESS_LIFETIME_SECONDS = 15 * 60;
export const REFRESH_LIFETIME_SECONDS = 7 * 86_400;

/** A token pair as the API returns it, valid for 15 minutes (access) and 7 days (refresh) from `now`. */
export function tokenPair(suffix = "1", now = NOW, overrides: Partial<TokenPair> = {}): TokenPair {
  return {
    access_token: `fake-access-${suffix}`,
    access_expires_at: new Date(now + ACCESS_LIFETIME_SECONDS * 1000).toISOString(),
    access_expires_in: ACCESS_LIFETIME_SECONDS,
    refresh_token: `fake-refresh-${suffix}`,
    refresh_expires_at: new Date(now + REFRESH_LIFETIME_SECONDS * 1000).toISOString(),
    refresh_expires_in: REFRESH_LIFETIME_SECONDS,
    user: ME,
    ...overrides,
  };
}

/** The session this server makes of a fresh token pair that arrived at `now`. */
export function session(suffix = "1", now = NOW): Session {
  return sessionFromTokenPair(tokenPair(suffix, now), now);
}

/** A session whose access token expired a minute before `now`, with a refresh token still valid. */
export function expiredAccessSession(suffix = "old", now = NOW): Session {
  const fresh = session(suffix, now);
  return { ...fresh, access: { ...fresh.access, expiresAt: now - 60_000 } };
}

/** The Cookie request header carrying `value` sealed with the test secret. */
export function cookieHeader(value: Session, secret = TEST_SESSION_SECRET): string {
  return `theme=dark; ${SESSION_COOKIE}=${sealSession(value, secret)}`;
}

/** Reads the session sealed into a Set-Cookie header value. */
export function sealedValueOf(setCookie: string | null): string | null {
  const match = new RegExp(`^${SESSION_COOKIE}=([^;]*)`).exec(setCookie ?? "");
  return match?.[1] ?? null;
}
