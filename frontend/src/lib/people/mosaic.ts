import type { EmployeeCard } from "@/lib/api/types";

import { wholeMonthsBetween } from "./dates";

/*
 * The People Mosaic: everyone as a tile, grouped by department. A tile's
 * colour is its department's; how strongly it is glazed says how long the
 * person has been here, in four steps so the difference is easy to see.
 */

export interface TenureBand {
  label: string;
  /** Tenure from this many whole years up to the next band. */
  fromYears: number;
  /** How much of the department colour fills the tile, in percent. */
  glaze: number;
}

const NEWEST: TenureBand = { label: "Under 1 year", fromYears: 0, glaze: 22 };

export const TENURE_BANDS: readonly TenureBand[] = [
  NEWEST,
  { label: "1 to 2 years", fromYears: 1, glaze: 46 },
  { label: "2 to 4 years", fromYears: 2, glaze: 72 },
  { label: "4 years or more", fromYears: 4, glaze: 100 },
];

/** The band for someone who joined on `joinDate`, seen from `today` (both "YYYY-MM-DD"). */
export function tenureBand(joinDate: string, today: string): TenureBand {
  const years = Math.max(0, wholeMonthsBetween(joinDate, today)) / 12;
  // The last band whose start has been reached: bands are listed from newest to longest.
  return TENURE_BANDS.findLast((band) => years >= band.fromYears) ?? NEWEST;
}

export interface MosaicDepartment {
  id: string;
  name: string;
  hue: number;
  people: EmployeeCard[];
}

/**
 * Groups people by department: the largest department first, and inside each
 * the longest-serving first, so every block runs from fully glazed to new.
 */
export function groupByDepartment(people: readonly EmployeeCard[]): MosaicDepartment[] {
  const byId = new Map<string, MosaicDepartment>();
  for (const person of people) {
    const { id, name, hue } = person.department;
    const department = byId.get(id) ?? { id, name, hue, people: [] };
    department.people.push(person);
    byId.set(id, department);
  }
  const departments = [...byId.values()];
  for (const department of departments) {
    department.people.sort((first, second) => first.join_date.localeCompare(second.join_date) || first.name.localeCompare(second.name));
  }
  return departments.sort((first, second) => second.people.length - first.people.length || first.name.localeCompare(second.name));
}
