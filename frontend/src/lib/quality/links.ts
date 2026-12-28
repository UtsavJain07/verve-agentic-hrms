/*
 * The Quality pages' addresses. A run's drill-down keeps its failing-items
 * filter (a category) and its page (a cursor) in the address, so the list
 * works without a script and a filtered view can be shared as a link.
 */

export const QUALITY_PAGE = "/app/admin/quality";

/** The longest category name the address may carry; anything longer is ignored. */
const MAX_CATEGORY = 100;

/** One run's drill-down. */
export function runHref(runId: string): string {
  return `${QUALITY_PAGE}/runs/${encodeURIComponent(runId)}`;
}

export interface ResultsQuery {
  category?: string;
  cursor?: string;
}

/** The drill-down with its failing items filtered to `category` and opened at `cursor`. */
export function resultsHref(runId: string, { category, cursor }: ResultsQuery = {}): string {
  const query = new URLSearchParams();
  if (category) {
    query.set("category", category);
  }
  if (cursor) {
    query.set("cursor", cursor);
  }
  const text = query.toString();
  return `${runHref(runId)}${text ? `?${text}` : ""}#failing-items`;
}

type SearchParams = Record<string, string | string[] | undefined>;

function single(value: string | string[] | undefined): string | undefined {
  const text = Array.isArray(value) ? value[0] : value;
  return text === undefined || text === "" ? undefined : text;
}

/** The filter and page from the address; a value repeated, empty or too long counts as absent. */
export function readResultsQuery(params: SearchParams): ResultsQuery {
  const category = single(params.category);
  const cursor = single(params.cursor);
  return {
    ...(category !== undefined && category.length <= MAX_CATEGORY ? { category } : {}),
    ...(cursor !== undefined ? { cursor } : {}),
  };
}

/** The fairness page of the requisition an in-app audit belongs to. */
export function auditHref(requisitionId: string): string {
  return `/app/recruiting/jobs/${encodeURIComponent(requisitionId)}/fairness`;
}
