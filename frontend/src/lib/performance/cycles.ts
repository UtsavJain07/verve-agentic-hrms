import { z } from "@/lib/zod";

import type { CycleKind, CycleView } from "./types";

/*
 * Review cycles: one per half year. H1 runs from 1 January to 30 June and
 * H2 from 1 July to 31 December; those dates follow from the half. Self
 * reviews are due mid-way through the last month and manager reviews on the
 * last day, unless HR picks other dates (the API only asks that the half has
 * started by the self review's due date, and that managers' reviews are due
 * on or after it).
 */

export interface CycleDates {
  starts_on: string;
  ends_on: string;
  self_due: string;
  manager_due: string;
}

export function cycleDates(kind: CycleKind, year: number): CycleDates {
  return kind === "h1"
    ? { starts_on: `${year}-01-01`, ends_on: `${year}-06-30`, self_due: `${year}-06-15`, manager_due: `${year}-06-30` }
    : { starts_on: `${year}-07-01`, ends_on: `${year}-12-31`, self_due: `${year}-12-15`, manager_due: `${year}-12-31` };
}

/** "H2 2026". */
export function defaultCycleName(kind: CycleKind, year: number): string {
  return `${kind.toUpperCase()} ${year}`;
}

/** Newest first: by year, then H2 before H1. */
export function newestFirst(cycles: readonly CycleView[]): CycleView[] {
  return [...cycles].sort((a, b) => b.year - a.year || b.kind.localeCompare(a.kind));
}

/** The cycle goals and reviews open on: the active one, else the newest closed one, else the newest of all. */
export function currentCycle(cycles: readonly CycleView[]): CycleView | null {
  const sorted = newestFirst(cycles);
  return sorted.find((cycle) => cycle.status === "active") ?? sorted.find((cycle) => cycle.status === "closed") ?? sorted[0] ?? null;
}

/**
 * The cycle the 9-box opens on: the newest closed one, whose reviews are
 * finished and whose placements are what calibration looks at; else the
 * active one. Drafts have no reviews, so they are never offered.
 */
export function calibrationCycle(cycles: readonly CycleView[]): CycleView | null {
  const sorted = newestFirst(cycles);
  return sorted.find((cycle) => cycle.status === "closed") ?? sorted.find((cycle) => cycle.status === "active") ?? null;
}

const YEAR_HINT = "Enter a year such as 2026.";

/** The form for creating (or, while in draft, editing) a cycle. */
export const cycleFormSchema = z
  .object({
    name: z.string().trim().min(3, "Give the cycle a name, such as H2 2026.").max(60, "Keep the name to 60 characters or fewer."),
    kind: z.enum(["h1", "h2"]),
    year: z.coerce.number<string>().int(YEAR_HINT).min(2000, YEAR_HINT).max(2100, YEAR_HINT),
    self_due: z.iso.date("Enter when self reviews are due."),
    manager_due: z.iso.date("Enter when manager reviews are due."),
  })
  .refine((cycle) => cycle.self_due >= cycleDates(cycle.kind, cycle.year).starts_on, {
    path: ["self_due"],
    message: "Self reviews cannot be due before the half year starts.",
  })
  .refine((cycle) => cycle.self_due <= cycle.manager_due, { path: ["manager_due"], message: "Manager reviews are due on or after the self reviews." });

export type CycleFormInput = z.input<typeof cycleFormSchema>;
export type CycleFormValues = z.output<typeof cycleFormSchema>;

function usualDues(kind: CycleKind, year: number): Pick<CycleDates, "self_due" | "manager_due"> {
  const { self_due, manager_due } = cycleDates(kind, year);
  return { self_due, manager_due };
}

/** The usual due dates for a half and year typed into the form, or null while the year is not one. */
export function suggestedDues(kind: CycleKind, year: string): Pick<CycleDates, "self_due" | "manager_due"> | null {
  const number = Number(year);
  return /^\d{4}$/.test(year.trim()) && number >= 2000 && number <= 2100 ? usualDues(kind, number) : null;
}

/** A new cycle's form: the half after the newest existing cycle, or the half `today` falls in. */
export function emptyCycleForm(today: string, cycles: readonly CycleView[]): CycleFormInput {
  const newest = newestFirst(cycles)[0];
  let kind: CycleKind;
  let year: number;
  if (newest) {
    kind = newest.kind === "h1" ? "h2" : "h1";
    year = newest.kind === "h1" ? newest.year : newest.year + 1;
  } else {
    kind = Number(today.slice(5, 7)) <= 6 ? "h1" : "h2";
    year = Number(today.slice(0, 4));
  }
  return { name: defaultCycleName(kind, year), kind, year: String(year), ...usualDues(kind, year) };
}

/** The form filled in from a draft cycle, for editing its name and due dates. */
export function cycleFormFor(cycle: CycleView): CycleFormInput {
  return { name: cycle.name, kind: cycle.kind, year: String(cycle.year), self_due: cycle.selfDue, manager_due: cycle.managerDue };
}

/** What creating a cycle sends. */
export type CycleCreateFields = CycleFormValues;
/** What editing a draft cycle can change: its name and due dates (its half and year stay). */
export type CyclePatch = Partial<Pick<CycleFormValues, "name" | "self_due" | "manager_due">>;

export function cycleChanges(cycle: CycleView, values: CycleFormValues): CyclePatch {
  const patch: CyclePatch = {};
  if (values.name !== cycle.name) {
    patch.name = values.name;
  }
  if (values.self_due !== cycle.selfDue) {
    patch.self_due = values.self_due;
  }
  if (values.manager_due !== cycle.managerDue) {
    patch.manager_due = values.manager_due;
  }
  return patch;
}

type CycleField = keyof CycleFormInput;

const CYCLE_FIELDS: ReadonlySet<string> = new Set<CycleField>(["name", "kind", "year", "self_due", "manager_due"]);

/** The dialog's field for a field the API named, or null when the dialog has none. */
export function cycleFieldFor(apiField: string): CycleField | null {
  return CYCLE_FIELDS.has(apiField) ? (apiField as CycleField) : null;
}
