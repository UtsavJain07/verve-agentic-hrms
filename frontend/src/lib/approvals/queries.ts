import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

/** The most a bulk decision takes, as the API allows; the inbox loads that many at once. */
export const INBOX_LIMIT = 50;
export const HISTORY_PAGE_SIZE = 25;

/** What waits for the signed-in person's decision, oldest first. */
export function inboxOptions() {
  return queryOptions({
    queryKey: queryKeys.approvals.inbox,
    queryFn: ({ signal }) =>
      unwrap(api.GET("/approvals", { params: { query: { status: "pending", mine: true, limit: INBOX_LIMIT } }, signal })),
  });
}

/** One approval with its impact brief and current version. */
export function approvalDetailOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.approvals.detail(id),
    queryFn: ({ signal }) => unwrap(api.GET("/approvals/{approval_id}", { params: { path: { approval_id: id } }, signal })),
  });
}

/** Every approval the person may see, newest first; the history tab keeps the decided ones. */
export function historyOptions() {
  return infiniteQueryOptions({
    queryKey: queryKeys.approvals.history,
    queryFn: ({ pageParam, signal }) =>
      unwrap(api.GET("/approvals", { params: { query: { cursor: pageParam ?? undefined, limit: HISTORY_PAGE_SIZE } }, signal })),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}
