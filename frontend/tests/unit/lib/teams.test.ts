import { describe, expect, it } from "vitest";

import type { EmployeeCard, OrgNode } from "@/lib/api/types";
import { seesEveryTeam, teamFromQuery, teamLeadsIn, withQuery } from "@/lib/org/teams";

const ARJUN_ID = "01a25e37-1d54-73de-a310-dedb1d2fdc6e";

function node(id: string, name: string, children: OrgNode[] = [], hasMore = false): OrgNode {
  return { employee: { id, name, title: `${name}'s title` } as EmployeeCard, children, has_more: hasMore };
}

/* Vikram leads Arjun and Isha; Arjun leads Priya; Isha's reports sit below the depth the API sent. */
const TREE = node("vikram", "Vikram Rao", [node("arjun", "Arjun Mehta", [node("priya", "Priya Nair")]), node("isha", "Isha Kapoor", [], true)]);

describe("teamLeadsIn", () => {
  it("lists everyone with direct reports, in name order", () => {
    expect(teamLeadsIn(TREE).map((lead) => lead.name)).toEqual(["Arjun Mehta", "Isha Kapoor", "Vikram Rao"]);
  });

  it("counts reports the API left below its depth", () => {
    expect(teamLeadsIn(TREE).find((lead) => lead.id === "isha")).toEqual({ id: "isha", name: "Isha Kapoor", title: "Isha Kapoor's title" });
  });

  it("finds no team in a company of one", () => {
    expect(teamLeadsIn(node("solo", "Solo Founder"))).toEqual([]);
  });
});

describe("seesEveryTeam", () => {
  it("is true for HR and admins only, as the API allows", () => {
    expect(seesEveryTeam({ role: "hr" })).toBe(true);
    expect(seesEveryTeam({ role: "admin" })).toBe(true);
    expect(seesEveryTeam({ role: "manager" })).toBe(false);
    expect(seesEveryTeam({ role: "employee" })).toBe(false);
  });
});

describe("teamFromQuery", () => {
  it("accepts a person's id", () => {
    expect(teamFromQuery(ARJUN_ID)).toBe(ARJUN_ID);
  });

  it("means your own team for anything else", () => {
    expect(teamFromQuery(undefined)).toBeUndefined();
    expect(teamFromQuery("")).toBeUndefined();
    expect(teamFromQuery("arjun")).toBeUndefined();
    expect(teamFromQuery([ARJUN_ID, ARJUN_ID])).toBeUndefined();
  });
});

describe("withQuery", () => {
  it("adds the values that are set, and nothing for the rest", () => {
    expect(withQuery("/app/leave/calendar", { month: "2026-12", team: undefined })).toBe("/app/leave/calendar?month=2026-12");
    expect(withQuery("/app/attendance/team", { date: "2026-12-09", manager: ARJUN_ID })).toBe(`/app/attendance/team?date=2026-12-09&manager=${ARJUN_ID}`);
  });

  it("leaves the path bare when nothing is set", () => {
    expect(withQuery("/app/attendance/team", { date: undefined, manager: "" })).toBe("/app/attendance/team");
  });
});
