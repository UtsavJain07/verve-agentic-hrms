import { infiniteQueryOptions, keepPreviousData } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

/** Events per page; the API allows up to 100. */
export const AUDIT_PAGE_SIZE = 50;

/** The filters the API offers; each one matches exactly. A type alias, so it fits the query key's record type. */
export type AuditQuery = {
  entity_type?: string;
  entity_id?: string;
  action?: string;
};

/** The audit log, newest first, a page at a time. */
export function auditEventsOptions(filters: AuditQuery) {
  return infiniteQueryOptions({
    queryKey: queryKeys.audit.events(filters),
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/audit/events", {
          params: { query: { ...filters, cursor: pageParam ?? undefined, limit: AUDIT_PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    // A new filter keeps the old events on screen (dimmed) until its own arrive.
    placeholderData: keepPreviousData,
  });
}
