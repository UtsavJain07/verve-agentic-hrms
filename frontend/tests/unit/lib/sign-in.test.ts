import { describe, expect, it } from "vitest";

import { OFFLINE_PROBLEM } from "@/lib/api/request";
import { parseRetryAfter, signInErrorMessage } from "@/lib/auth/sign-in";
import type { Problem } from "@/lib/problem";

const NOW = Date.UTC(2026, 11, 10, 5, 0, 0);

function failure(status: number, retryAfterSeconds: number | null = null, extra: Partial<Problem> = {}) {
  return { ok: false as const, problem: { type: "about:blank", title: "Failed", status, ...extra }, retryAfterSeconds };
}

describe("parseRetryAfter", () => {
  it("reads seconds and HTTP dates, and nothing else", () => {
    expect(parseRetryAfter("30", NOW)).toBe(30);
    expect(parseRetryAfter("2.2", NOW)).toBe(3);
    expect(parseRetryAfter("-5", NOW)).toBe(0);
    expect(parseRetryAfter(new Date(NOW + 90_000).toUTCString(), NOW)).toBe(90);
    expect(parseRetryAfter(null, NOW)).toBeNull();
    expect(parseRetryAfter("  ", NOW)).toBeNull();
    expect(parseRetryAfter("soon", NOW)).toBeNull();
  });
});

describe("signInErrorMessage", () => {
  it("says how long to wait after too many attempts", () => {
    expect(signInErrorMessage(failure(429, 45))).toBe("Too many sign-in attempts. Try again in 45 seconds.");
    expect(signInErrorMessage(failure(429, 1))).toBe("Too many sign-in attempts. Try again in 1 second.");
    expect(signInErrorMessage(failure(429, 600))).toBe("Too many sign-in attempts. Try again in 10 minutes.");
    expect(signInErrorMessage(failure(429))).toBe("Too many sign-in attempts. Wait a little, then try again.");
  });

  it("explains each failure in plain words", () => {
    expect(signInErrorMessage(failure(401))).toMatch(/don't match an account/);
    expect(signInErrorMessage(failure(404))).toMatch(/turned off on this server/);
    expect(signInErrorMessage(failure(500))).toMatch(/not set up for sessions/);
    expect(signInErrorMessage(failure(502))).toMatch(/unreachable/);
    expect(signInErrorMessage({ ok: false, problem: OFFLINE_PROBLEM, retryAfterSeconds: null })).toBe(OFFLINE_PROBLEM.detail);
    expect(signInErrorMessage(failure(418, null, { detail: "Short and stout." }))).toBe("Short and stout.");
  });
});
