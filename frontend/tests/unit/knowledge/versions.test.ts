import { describe, expect, it } from "vitest";

import { audienceBadges, audienceSentence, isEveryone, rolesText } from "@/lib/knowledge/audience";
import { formatDateFrom, formatLongDate, isIsoDate } from "@/lib/knowledge/dates";
import { draftState, passagesText } from "@/lib/knowledge/labels";
import { toVersionSummaryView } from "@/lib/knowledge/mappers";
import type { AudienceView, VersionSummaryView } from "@/lib/knowledge/types";
import { inForceText, scheduledText, versionRole, versionRoles, versionToShow } from "@/lib/knowledge/versions";

import { versionSummarySource } from "../../support/knowledge";

const TODAY = "2026-10-26";

function version(id: string, number: number, status: VersionSummaryView["status"], effectiveFrom: string, flags: { inForce?: boolean; scheduled?: boolean } = {}): VersionSummaryView {
  return toVersionSummaryView(
    versionSummarySource({ id, number, status, effective_from: effectiveFrom, in_force: flags.inForce ?? false, scheduled: flags.scheduled ?? false }),
  );
}

const v1 = version("v1", 1, "superseded", "2025-04-01");
const v2 = version("v2", 2, "published", "2026-04-01", { inForce: true });
const v3 = version("v3", 3, "published", "2026-11-01", { scheduled: true });
const v4 = version("v4", 4, "draft", "2027-01-01");

describe("version roles", () => {
  it("sorts a policy's versions into in force, scheduled, draft and replaced, as the API marks them", () => {
    const roles = versionRoles([v1, v2, v3, v4]);
    expect(roles.inForce?.id).toBe("v2");
    expect(roles.scheduled.map((item) => item.id)).toEqual(["v3"]);
    expect(roles.draft?.id).toBe("v4");
    expect(roles.superseded.map((item) => item.id)).toEqual(["v1"]);
    expect([v1, v2, v3, v4].map(versionRole)).toEqual(["superseded", "in-force", "scheduled", "draft"]);
  });

  it("treats a published version that is neither in force nor scheduled as replaced, before the nightly tidy", () => {
    const replaced = version("v2", 2, "published", "2026-04-01");
    const now = version("v3", 3, "published", "2026-11-01", { inForce: true });
    const roles = versionRoles([replaced, now]);
    expect(roles.inForce?.id).toBe("v3");
    expect(roles.superseded.map((item) => item.id)).toEqual(["v2"]);
    expect(roles.scheduled).toEqual([]);
    expect(versionRole(version("v5", 5, "archived", "2024-01-01"))).toBe("archived");
  });

  it("opens the version asked for, else the one in force, then the scheduled one, then the draft", () => {
    expect(versionToShow([v1, v2, v3], "v1")?.id).toBe("v1");
    expect(versionToShow([v1, v2, v3], "missing")?.id).toBe("v2");
    expect(versionToShow([v3, v4], null)?.id).toBe("v3");
    expect(versionToShow([v4], null)?.id).toBe("v4");
    expect(versionToShow([], null)).toBeNull();
  });

  it("writes the version in force and the one scheduled the way the library shows them", () => {
    expect(inForceText(v2)).toBe("v2 · in force since 1 April 2026");
    expect(scheduledText(v3, TODAY)).toBe("Scheduled: v3 from 1 November");
    expect(scheduledText(v4, TODAY)).toBe("Scheduled: v4 from 1 January 2027");
  });
});

describe("dates", () => {
  it("are read as calendar dates, never shifted by the browser's zone", () => {
    expect(formatLongDate("2026-04-01")).toBe("1 April 2026");
    expect(formatDateFrom("2026-11-01", TODAY)).toBe("1 November");
    expect(isIsoDate("2026-02-29")).toBe(false);
    expect(isIsoDate("2028-02-29")).toBe(true);
    expect(isIsoDate("1 April")).toBe(false);
  });
});

describe("audiences", () => {
  const engineering = { id: "dept-eng", name: "Engineering" };
  const pune = { id: "loc-pune", name: "Pune Office" };

  function audience(overrides: Partial<AudienceView>): AudienceView {
    return { roles: [], departments: [], locations: [], ...overrides };
  }

  it("names roles in plain words", () => {
    expect(rolesText(["manager"])).toBe("Managers only");
    expect(rolesText(["hr"])).toBe("HR only");
    expect(rolesText(["hr", "manager"])).toBe("Managers and HR");
    expect(rolesText(["admin", "hr", "employee"])).toBe("Employees, HR and admins");
  });

  it("has one badge per limit, and none for everyone", () => {
    expect(audienceBadges(audience({}))).toEqual([]);
    expect(isEveryone(audience({}))).toBe(true);
    expect(audienceBadges(audience({ roles: ["manager"], departments: [engineering], locations: [pune] })).map((badge) => badge.label)).toEqual([
      "Managers only",
      "Engineering",
      "Pune Office",
    ]);
  });

  it("says who may read it in one sentence", () => {
    expect(audienceSentence(audience({}))).toBe("Everyone");
    expect(audienceSentence(audience({ roles: ["manager"], departments: [engineering], locations: [pune] }))).toBe("Managers in Engineering at Pune Office");
    expect(audienceSentence(audience({ locations: [pune] }))).toBe("Everyone at Pune Office");
  });
});

describe("labels", () => {
  it("say where a draft stands and count passages", () => {
    expect(draftState("embedding").label).toBe("Reading…");
    expect(draftState("indexed").label).toBe("Ready to publish");
    expect(draftState("failed").tone).toBe("danger");
    expect(passagesText(1)).toBe("1 passage");
    expect(passagesText(1204)).toBe("1,204 passages");
  });
});
