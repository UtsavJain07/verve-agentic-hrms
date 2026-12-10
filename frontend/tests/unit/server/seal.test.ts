// @vitest-environment node
import { describe, expect, it } from "vitest";

import { deriveSealKey, seal, unseal } from "@/lib/server/seal";
import { SESSION_COOKIE, isSessionAlive, needsRefresh, unsealSession, sealSession } from "@/lib/server/session";

import { NOW, TEST_SESSION_SECRET, expiredAccessSession, session } from "../../support/session";

const OTHER_SECRET = "another-test-secret-not-real-fedcba9876543210";

/** Flips one bit of the byte at `index` inside the sealed payload (after the "v1." prefix). */
function flipBit(sealed: string, index: number): string {
  const raw = Buffer.from(sealed.slice(3), "base64url");
  raw[index] = (raw[index] ?? 0) ^ 0x01;
  return `v1.${raw.toString("base64url")}`;
}

describe("seal and unseal", () => {
  it("round-trips any JSON value", () => {
    const value = { a: 1, nested: { list: ["x", "y"] }, text: "Priya — ✓" };
    expect(unseal(seal(value, TEST_SESSION_SECRET, "purpose"), TEST_SESSION_SECRET, "purpose")).toEqual(value);
  });

  it("gives a different string every time (a fresh IV per seal)", () => {
    const first = seal({ a: 1 }, TEST_SESSION_SECRET, "purpose");
    const second = seal({ a: 1 }, TEST_SESSION_SECRET, "purpose");
    expect(first).not.toBe(second);
    expect(first.startsWith("v1.")).toBe(true);
  });

  it("hides the content", () => {
    const sealed = seal({ token: "fake-access-visible?" }, TEST_SESSION_SECRET, "purpose");
    expect(sealed).not.toContain("fake-access");
    expect(Buffer.from(sealed.slice(3), "base64url").toString("latin1")).not.toContain("fake-access");
  });

  it("rejects a tampered value: any flipped bit in the IV, ciphertext or tag", () => {
    const sealed = seal({ role: "employee" }, TEST_SESSION_SECRET, "purpose");
    const length = Buffer.from(sealed.slice(3), "base64url").length;
    for (const index of [0, 11, 12, 20, length - 17, length - 1]) {
      expect(unseal(flipBit(sealed, index), TEST_SESSION_SECRET, "purpose")).toBeNull();
    }
  });

  it("rejects a value sealed with another secret", () => {
    const sealed = seal({ role: "admin" }, OTHER_SECRET, "purpose");
    expect(unseal(sealed, TEST_SESSION_SECRET, "purpose")).toBeNull();
  });

  it("rejects a value sealed for another purpose", () => {
    const sealed = seal({ role: "admin" }, TEST_SESSION_SECRET, "another-cookie");
    expect(unseal(sealed, TEST_SESSION_SECRET, "purpose")).toBeNull();
  });

  it.each(["", "v1.", "v2.abc", "not-sealed", "v1.AAAA", `v1.${"A".repeat(40)}`])("returns null for garbage %j", (value) => {
    expect(unseal(value, TEST_SESSION_SECRET, "purpose")).toBeNull();
  });

  it("derives a 256-bit key with HKDF, different per secret", () => {
    expect(deriveSealKey(TEST_SESSION_SECRET)).toHaveLength(32);
    expect(deriveSealKey(TEST_SESSION_SECRET).equals(deriveSealKey(OTHER_SECRET))).toBe(false);
  });
});

describe("session cookies", () => {
  it("round-trips a session", () => {
    const value = session();
    expect(unsealSession(sealSession(value, TEST_SESSION_SECRET), TEST_SESSION_SECRET)).toEqual(value);
  });

  it("refuses a sealed value that is not shaped like a session", () => {
    const sealed = seal({ access: "nope" }, TEST_SESSION_SECRET, SESSION_COOKIE);
    expect(unsealSession(sealed, TEST_SESSION_SECRET)).toBeNull();
    expect(unsealSession(undefined, TEST_SESSION_SECRET)).toBeNull();
  });

  it("refuses a session sealed with another secret", () => {
    expect(unsealSession(sealSession(session(), OTHER_SECRET), TEST_SESSION_SECRET)).toBeNull();
  });

  it("knows when the access token needs renewing and when the session is over", () => {
    expect(needsRefresh(session("1", NOW), NOW)).toBe(false);
    expect(needsRefresh(expiredAccessSession("1", NOW), NOW)).toBe(true);
    // Ten seconds of margin: a token about to expire is renewed before it is sent.
    expect(needsRefresh(session("1", NOW), NOW + 15 * 60_000 - 5_000)).toBe(true);
    expect(isSessionAlive(session("1", NOW), NOW)).toBe(true);
    expect(isSessionAlive(session("1", NOW), NOW + 8 * 86_400_000)).toBe(false);
  });

  it("keeps a token-free viewer for the pages", () => {
    const { viewer } = session();
    expect(viewer).toEqual({
      userId: "0193a7c2-0000-7000-8000-000000000001",
      email: "priya.nair@example.com",
      role: "employee",
      permissions: ["directory.read", "leave.apply"],
      employee: {
        id: "0193a7c2-0000-7000-8000-0000000000e1",
        code: "EMP-1042",
        name: "Priya Nair",
        title: "Software Engineer",
        tileColor: "#e07a5f",
      },
    });
    expect(JSON.stringify(viewer)).not.toContain("fake-");
  });
});
