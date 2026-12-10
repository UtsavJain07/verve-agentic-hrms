import { describe, expect, it } from "vitest";

import { hasAuditFilters, toAuditQuery } from "@/components/admin/audit/audit-filters";
import { toUsersQuery } from "@/components/admin/users/users-filters";

const PERSON_ID = "01a25cff-7014-74dd-8323-b0fe7defec5a";

describe("toAuditQuery", () => {
  it("sends only the filters that are set", () => {
    expect(toAuditQuery({ type: null, action: null, about: null })).toEqual({});
    expect(toAuditQuery({ type: "employee", action: "employee.created", about: PERSON_ID })).toEqual({
      entity_type: "employee",
      action: "employee.created",
      entity_id: PERSON_ID,
    });
  });

  it("drops what a hand-edited URL got wrong instead of sending it", () => {
    expect(toAuditQuery({ type: "  ", action: "x".repeat(101), about: "not-an-id" })).toEqual({});
  });

  it("knows when anything narrows the log", () => {
    expect(hasAuditFilters({ type: null, action: null, about: null })).toBe(false);
    expect(hasAuditFilters({ type: null, action: null, about: PERSON_ID })).toBe(true);
  });
});

describe("toUsersQuery", () => {
  it("sends trimmed search text and the role, and nothing when they are blank", () => {
    expect(toUsersQuery({ q: "  meera ", role: "hr" })).toEqual({ q: "meera", role: "hr" });
    expect(toUsersQuery({ q: "   ", role: null })).toEqual({});
  });
});
