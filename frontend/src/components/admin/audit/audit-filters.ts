import { parseAsString, useQueryStates, type Values } from "nuqs";

import type { AuditQuery } from "@/lib/audit/queries";

/*
 * The audit log's filters live in the URL (?type=employee&action=…&about=…),
 * so a filtered view can be bookmarked and shared, and a profile can link to
 * "everything about this person".
 */

export const auditFilterParsers = {
  /** The kind of thing, such as "employee". */
  type: parseAsString,
  /** The exact action, such as "employee.created". */
  action: parseAsString,
  /** One thing's id: everything recorded about it. */
  about: parseAsString,
};

export type AuditFilters = Values<typeof auditFilterParsers>;

export function useAuditFilters() {
  return useQueryStates(auditFilterParsers, { history: "replace" });
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** The API refuses longer filter values. */
const MAX_FILTER_LENGTH = 100;

function cleaned(value: string | null): string | undefined {
  const text = value?.trim() ?? "";
  return text === "" || text.length > MAX_FILTER_LENGTH ? undefined : text;
}

/** The API query for the URL's filters. Values a hand-edited URL got wrong are dropped, not sent. */
export function toAuditQuery(filters: AuditFilters): AuditQuery {
  const query: AuditQuery = {};
  const type = cleaned(filters.type);
  const action = cleaned(filters.action);
  if (type) {
    query.entity_type = type;
  }
  if (action) {
    query.action = action;
  }
  if (filters.about && UUID.test(filters.about)) {
    query.entity_id = filters.about;
  }
  return query;
}

export function hasAuditFilters(filters: AuditFilters): boolean {
  return filters.type !== null || filters.action !== null || filters.about !== null;
}
