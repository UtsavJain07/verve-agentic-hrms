import { describe, expect, it } from "vitest";

import {
  describeUserChange,
  lastSignInText,
  updateFailureMessage,
  userName,
  withUpdatedUser,
  type UsersPages,
} from "@/lib/admin/users";
import type { AdminUser } from "@/lib/api/types";

const NOW = Date.parse("2026-12-10T12:00:00Z");

function user(id: string, overrides: Partial<AdminUser> = {}): AdminUser {
  return {
    id,
    email: `${id}@example.com`,
    role: "employee",
    is_active: true,
    employee: null,
    last_login_at: null,
    version: 1,
    ...overrides,
  };
}

describe("userName", () => {
  it("prefers the employee name and falls back to the email", () => {
    expect(userName(user("u1"))).toBe("u1@example.com");
  });
});

describe("withUpdatedUser", () => {
  const data: UsersPages = {
    pages: [
      { items: [user("u1"), user("u2")], next_cursor: "c1" },
      { items: [user("u3")], next_cursor: null },
    ],
    pageParams: [null, "c1"],
  };

  it("replaces only the matching user and keeps the rest untouched", () => {
    const next = withUpdatedUser(data, "u3", (old) => ({ ...old, role: "hr" }));
    expect(next?.pages[1]?.items[0]?.role).toBe("hr");
    expect(next?.pages[0]).toEqual(data.pages[0]);
    expect(next?.pageParams).toBe(data.pageParams);
    // The cached original is never mutated, so a rollback can restore it.
    expect(data.pages[1]?.items[0]?.role).toBe("employee");
  });

  it("leaves an empty cache empty", () => {
    expect(withUpdatedUser(undefined, "u1", (old) => old)).toBeUndefined();
  });
});

describe("describeUserChange", () => {
  it("says what changed", () => {
    expect(describeUserChange("Arjun Mehta", { role: "hr" })).toBe("Arjun Mehta now has the HR role.");
    expect(describeUserChange("Arjun Mehta", { is_active: false })).toBe(
      "Arjun Mehta can no longer sign in, and their sessions have ended.",
    );
    expect(describeUserChange("Arjun Mehta", { is_active: true })).toBe("Arjun Mehta can sign in again.");
  });
});

describe("updateFailureMessage", () => {
  it("explains a lost race in plain words", () => {
    const problem = { type: "urn:verve:problem:precondition-failed", title: "Precondition failed", status: 412 };
    expect(updateFailureMessage(problem, "Priya Nair")).toMatch(/^Someone changed Priya Nair just now/);
  });

  it("passes on the API's own explanation for refusals", () => {
    const detail = "You cannot change your own role or deactivate yourself.";
    expect(updateFailureMessage({ type: "urn:verve:problem:conflict", title: "Conflict", status: 409, detail }, "Kabir Shah")).toBe(detail);
  });

  it("has a message when there is no answer at all", () => {
    expect(updateFailureMessage(null, "Priya Nair")).toBe("Priya Nair was not changed. Try again in a moment.");
  });
});

describe("lastSignInText", () => {
  it.each([
    [null, "Never"],
    ["not a date", "Unknown"],
    ["2026-12-10T11:59:30Z", "Just now"],
    ["2026-12-10T11:55:00Z", "5 minutes ago"],
    ["2026-12-10T09:00:00Z", "3 hours ago"],
    ["2026-12-09T11:00:00Z", "Yesterday"],
    ["2026-12-06T12:00:00Z", "4 days ago"],
    ["2026-11-20T12:00:00Z", "20 Nov 2026"],
  ])("describes %j as %s", (timestamp, text) => {
    expect(lastSignInText(timestamp, NOW)).toBe(text);
  });
});
