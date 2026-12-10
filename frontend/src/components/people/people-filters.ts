import { parseAsBoolean, parseAsString, parseAsStringLiteral, useQueryStates, type Values } from "nuqs";

import type { PeopleListParams } from "@/lib/api/query-keys";

/*
 * The directory's filters live in the URL (?q=…&department=…&view=grid), so a
 * filtered view can be bookmarked, shared and restored with Back. nuqs keeps
 * the URL and React state in step.
 */

export const STATUSES = ["active", "notice", "exited"] as const;
export const SORTS = ["name", "code", "join_date"] as const;
export const VIEWS = ["table", "grid"] as const;

export type DirectoryView = (typeof VIEWS)[number];

export const peopleFilterParsers = {
  q: parseAsString.withDefault(""),
  department: parseAsString,
  location: parseAsString,
  status: parseAsStringLiteral(STATUSES),
  sort: parseAsStringLiteral(SORTS).withDefault("name"),
  view: parseAsStringLiteral(VIEWS).withDefault("table"),
  /** ?add=true opens the "Add employee" dialog (the command palette links here). */
  add: parseAsBoolean.withDefault(false),
};

export type PeopleFilters = Values<typeof peopleFilterParsers>;

export function usePeopleFilters() {
  // Filters replace the history entry instead of piling up one per keystroke.
  return useQueryStates(peopleFilterParsers, { history: "replace" });
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The API query for a set of filters. Blank search text and malformed ids
 * (from a hand-edited URL) are dropped rather than sent, so a bad link shows
 * everyone instead of an error.
 */
export function toPeopleListParams(filters: Pick<PeopleFilters, "q" | "department" | "location" | "status" | "sort">): PeopleListParams {
  const params: PeopleListParams = { sort: filters.sort };
  const q = filters.q.trim().slice(0, 100);
  if (q !== "") {
    params.q = q;
  }
  if (filters.department && UUID.test(filters.department)) {
    params.department_id = filters.department;
  }
  if (filters.location && UUID.test(filters.location)) {
    params.location_id = filters.location;
  }
  if (filters.status) {
    params.status = filters.status;
  }
  return params;
}

/** True when anything narrows the list, so "Clear filters" has something to clear. */
export function hasActiveFilters(filters: Pick<PeopleFilters, "q" | "department" | "location" | "status">): boolean {
  return filters.q.trim() !== "" || filters.department !== null || filters.location !== null || filters.status !== null;
}
