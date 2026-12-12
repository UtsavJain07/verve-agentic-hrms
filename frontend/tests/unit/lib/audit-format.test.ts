import { describe, expect, it } from "vitest";

import type { AuditVerifyResult } from "@/lib/api/types";
import {
  AUDIT_ACTION_GROUPS,
  ENTITY_TYPES,
  brokenTileIndex,
  chainVerdict,
  entityLabel,
  fieldChanges,
  formatAuditValue,
  humanizeKey,
  profileHref,
  verifyReasonText,
} from "@/lib/audit/format";

const PERSON_ID = "01a25cff-7014-74dd-8323-b0fe7defec5a";

function verified(overrides: Partial<AuditVerifyResult> = {}): AuditVerifyResult {
  return {
    ok: true,
    checked: 17,
    first_broken_seq: null,
    reason: null,
    verified_at: "2026-12-09T22:52:53.183Z",
    ...overrides,
  };
}

describe("humanizeKey and entityLabel", () => {
  it.each([
    ["first_name", "First name"],
    ["manager_id", "Manager ID"],
    ["is_active", "Is active"],
    ["role", "Role"],
  ])("turns %s into %s", (key, label) => {
    expect(humanizeKey(key)).toBe(label);
  });

  it("names the kinds of things the API knows, and humanizes the rest", () => {
    expect(entityLabel("employee_private")).toBe("Private record");
    expect(entityLabel("compensation")).toBe("Pay");
    expect(entityLabel("leave_request")).toBe("Leave request");
    expect(entityLabel("regularisation")).toBe("Attendance correction");
    expect(entityLabel("payroll_run")).toBe("Payroll run");
    expect(entityLabel("badge")).toBe("Badge");
  });

  it("gives every kind in the filter a name of its own", () => {
    const labels = ENTITY_TYPES.map((type) => entityLabel(type));
    expect(new Set(labels).size).toBe(ENTITY_TYPES.length);
  });
});

describe("AUDIT_ACTION_GROUPS", () => {
  const actions = AUDIT_ACTION_GROUPS.flatMap((group) => group.actions);

  it("lists every action once", () => {
    expect(new Set(actions).size).toBe(actions.length);
  });

  it("keeps groups and the actions in each in alphabetical order, so the filter is easy to scan", () => {
    const labels = AUDIT_ACTION_GROUPS.map((group) => group.label);
    expect(labels).toEqual([...labels].sort());
    for (const group of AUDIT_ACTION_GROUPS) {
      expect(group.actions).toEqual([...group.actions].sort());
    }
  });
});

describe("profileHref", () => {
  it("links events about a person to their profile", () => {
    expect(profileHref({ entity_type: "employee_private", entity_id: PERSON_ID })).toBe(`/app/people/${PERSON_ID}`);
  });

  it("does not link users, departments or events without an id", () => {
    expect(profileHref({ entity_type: "user", entity_id: PERSON_ID })).toBeNull();
    expect(profileHref({ entity_type: "employee", entity_id: null })).toBeNull();
  });
});

describe("formatAuditValue", () => {
  it.each([
    [null, "empty"],
    ["", "empty"],
    [true, "Yes"],
    [false, "No"],
    [42, "42"],
    ["hr", "hr"],
    [["SQL", "Python"], "SQL, Python"],
    [[], "empty"],
    [{ city: "Pune" }, '{"city":"Pune"}'],
  ])("shows %j as %s", (value, text) => {
    expect(formatAuditValue(value)).toBe(text);
  });
});

describe("fieldChanges", () => {
  it("lists every field once, alphabetically, with both sides", () => {
    expect(fieldChanges({ role: "employee", is_active: true }, { role: "hr" })).toEqual([
      { field: "is_active", label: "Is active", before: "Yes", after: null },
      { field: "role", label: "Role", before: "employee", after: "hr" },
    ]);
  });

  it("has no before side for something just created", () => {
    expect(fieldChanges(null, { code: "EMP-1151" })).toEqual([{ field: "code", label: "Code", before: null, after: "EMP-1151" }]);
  });

  it("is empty when the event changed no fields", () => {
    expect(fieldChanges(null, null)).toEqual([]);
  });
});

describe("chainVerdict", () => {
  it("reports an intact chain with how many events were checked", () => {
    const verdict = chainVerdict(verified());
    expect(verdict.ok).toBe(true);
    expect(verdict.headline).toBe("Chain intact");
    expect(verdict.detail).toMatch(/^All 17 events are unchanged and linked in order\. Checked .+\.$/);
  });

  it("words a chain of one event and an empty chain properly", () => {
    expect(chainVerdict(verified({ checked: 1 })).detail).toMatch(/^The only event is unchanged\./);
    expect(chainVerdict(verified({ checked: 0 })).detail).toMatch(/^There are no events to check yet\./);
  });

  it("names the first broken event and explains the reason", () => {
    const verdict = chainVerdict(verified({ ok: false, first_broken_seq: 9, reason: "hash mismatch" }));
    expect(verdict.ok).toBe(false);
    expect(verdict.headline).toBe("Chain broken");
    expect(verdict.detail).toContain("Event #9 fails the check.");
    expect(verdict.detail).toContain(verifyReasonText("hash mismatch"));
  });

  it("explains each reason the API gives in its own words", () => {
    const reasons = ["hash mismatch", "broken link", "missing event", "unchained event"].map(verifyReasonText);
    expect(new Set(reasons).size).toBe(4);
    expect(verifyReasonText("something new")).toBe("It does not match the chain.");
    expect(verifyReasonText(null)).toBe("It does not match the chain.");
  });
});

describe("brokenTileIndex", () => {
  it("is null for an intact chain", () => {
    expect(brokenTileIndex(verified(), 12)).toBeNull();
  });

  it("places the broken event roughly where it sits in the chain", () => {
    expect(brokenTileIndex(verified({ ok: false, first_broken_seq: 1, checked: 100 }), 12)).toBe(0);
    expect(brokenTileIndex(verified({ ok: false, first_broken_seq: 51, checked: 100 }), 12)).toBe(6);
    expect(brokenTileIndex(verified({ ok: false, first_broken_seq: 500, checked: 100 }), 12)).toBe(11);
  });

  it("uses the last tile when the API names no event", () => {
    expect(brokenTileIndex(verified({ ok: false, first_broken_seq: null, reason: "missing event" }), 12)).toBe(11);
  });
});
