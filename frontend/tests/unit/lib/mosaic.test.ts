import { describe, expect, it } from "vitest";

import { TENURE_BANDS, groupByDepartment, tenureBand } from "@/lib/people/mosaic";

import { ENGINEERING, SALES, card } from "../../support/people";

const TODAY = "2026-12-10";

describe("tenureBand", () => {
  it.each([
    ["2026-12-10", "Under 1 year"],
    ["2025-12-11", "Under 1 year"],
    ["2025-12-10", "1 to 2 years"],
    ["2024-12-10", "2 to 4 years"],
    ["2022-12-11", "2 to 4 years"],
    ["2022-12-10", "4 years or more"],
    ["2015-01-01", "4 years or more"],
  ])("someone who joined on %s has been here %s", (joined, label) => {
    expect(tenureBand(joined, TODAY).label).toBe(label);
  });

  it("treats a start date still to come as new", () => {
    expect(tenureBand("2027-01-04", TODAY).label).toBe("Under 1 year");
  });

  it("glazes longer tenure more fully", () => {
    const glazes = TENURE_BANDS.map((band) => band.glaze);
    expect(glazes).toEqual([...glazes].sort((a, b) => a - b));
    expect(glazes.at(-1)).toBe(100);
  });
});

describe("groupByDepartment", () => {
  it("puts the largest department first, longest-serving people first inside it", () => {
    const people = [
      card({ name: "Zoya Ali", department: SALES, join_date: "2025-01-01" }),
      card({ name: "Dev Kapoor", department: ENGINEERING, join_date: "2026-02-01" }),
      card({ name: "Asha Rao", department: ENGINEERING, join_date: "2021-05-01" }),
      card({ name: "Bala Iyer", department: ENGINEERING, join_date: "2021-05-01" }),
    ];
    const departments = groupByDepartment(people);
    expect(departments.map((department) => [department.name, department.people.map((person) => person.name)])).toEqual([
      ["Engineering", ["Asha Rao", "Bala Iyer", "Dev Kapoor"]],
      ["Sales", ["Zoya Ali"]],
    ]);
    expect(departments[0]?.hue).toBe(ENGINEERING.hue);
  });

  it("gives nothing for nobody", () => {
    expect(groupByDepartment([])).toEqual([]);
  });
});
