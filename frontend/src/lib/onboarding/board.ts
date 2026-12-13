import type { ChecklistsParams } from "@/lib/api/query-keys";

import type { ChecklistKind, ChecklistStatus } from "./types";

/*
 * The onboarding board's filters: which kind of checklist, and which status.
 * The board opens on every checklist still in progress.
 */

export type KindFilter = "all" | ChecklistKind;
export type StatusFilter = "all" | ChecklistStatus;

export interface BoardFilters {
  kind: KindFilter;
  status: StatusFilter;
}

export const DEFAULT_BOARD_FILTERS: BoardFilters = { kind: "all", status: "active" };

export const KIND_FILTERS: readonly { value: KindFilter; label: string }[] = [
  { value: "all", label: "Everyone" },
  { value: "onboarding", label: "Joining" },
  { value: "offboarding", label: "Leaving" },
];

export const STATUS_FILTERS: readonly { value: StatusFilter; label: string }[] = [
  { value: "active", label: "In progress" },
  { value: "completed", label: "Completed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "all", label: "Any status" },
];

const STATUS_VALUES: ReadonlySet<string> = new Set(STATUS_FILTERS.map((filter) => filter.value));

/** A status filter from the select's value, or the default for anything else. */
export function asStatusFilter(value: string): StatusFilter {
  return STATUS_VALUES.has(value) ? (value as StatusFilter) : DEFAULT_BOARD_FILTERS.status;
}

/** The list request's query for the filters: "all" asks for no filter. */
export function checklistsParams(filters: BoardFilters): ChecklistsParams {
  const params: ChecklistsParams = {};
  if (filters.kind !== "all") {
    params.kind = filters.kind;
  }
  if (filters.status !== "all") {
    params.status = filters.status;
  }
  return params;
}

const EMPTY_BY_STATUS: Record<StatusFilter, string> = {
  active: "No checklist is in progress",
  completed: "No checklist is completed yet",
  cancelled: "No checklist was cancelled",
  all: "There are no checklists yet",
};

/** What the board says when the filters match nothing. */
export function emptyBoardText(filters: BoardFilters): string {
  const people = filters.kind === "onboarding" ? " for people joining" : filters.kind === "offboarding" ? " for people leaving" : "";
  return `${EMPTY_BY_STATUS[filters.status]}${people}.`;
}
