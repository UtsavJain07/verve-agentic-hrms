import { parseAsString, parseAsStringLiteral, useQueryStates, type Values } from "nuqs";

import type { CopilotRunOutcome, CopilotRunStatus } from "@/lib/api/types";
import { OUTCOME_LABELS, RUN_STATUS_LABELS } from "@/lib/copilot/inspector";

import type { RunsQuery } from "./queries";

/*
 * The runs list's filters live in the URL (?status=failed&person=…), so a
 * filtered list can be bookmarked and shared. Only admins filter by person.
 */

export const RUN_STATUSES = Object.keys(RUN_STATUS_LABELS) as CopilotRunStatus[];
export const RUN_OUTCOMES = Object.keys(OUTCOME_LABELS) as CopilotRunOutcome[];

export const runsFilterParsers = {
  status: parseAsStringLiteral(RUN_STATUSES),
  outcome: parseAsStringLiteral(RUN_OUTCOMES),
  /** One person's runs: their user id. */
  person: parseAsString,
};

export type RunsFilters = Values<typeof runsFilterParsers>;

export const NO_RUNS_FILTERS: RunsFilters = { status: null, outcome: null, person: null };

export function useRunsFilters() {
  return useQueryStates(runsFilterParsers, { history: "replace" });
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The API query for the URL's filters. A person is sent for admins only (the API refuses it from anyone else), and only as a well-formed id. */
export function toRunsQuery(filters: RunsFilters, isAdmin: boolean): RunsQuery {
  const query: RunsQuery = {};
  if (filters.status) {
    query.status = filters.status;
  }
  if (filters.outcome) {
    query.outcome = filters.outcome;
  }
  if (isAdmin && filters.person && UUID.test(filters.person)) {
    query.user_id = filters.person;
  }
  return query;
}

export function hasRunsFilters(filters: RunsFilters): boolean {
  return filters.status !== null || filters.outcome !== null || filters.person !== null;
}
