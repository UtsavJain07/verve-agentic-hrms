import { infiniteQueryOptions, keepPreviousData, queryOptions, skipToken } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { LeaveRange } from "@/lib/api/types";

/** Requests per page of "My requests". */
export const REQUESTS_PAGE_SIZE = 20;

export function leaveTypesOptions() {
  return queryOptions({
    queryKey: queryKeys.leave.types,
    queryFn: ({ signal }) => unwrap(api.GET("/leave/types", { signal })),
    staleTime: 10 * 60_000,
  });
}

/** The signed-in person's balance of each leave type. */
export function balancesOptions() {
  return queryOptions({
    queryKey: queryKeys.leave.balances,
    queryFn: ({ signal }) => unwrap(api.GET("/leave/balances", { signal })),
  });
}

/** The signed-in person's own requests, newest first. */
export function myRequestsOptions() {
  return infiniteQueryOptions({
    queryKey: queryKeys.leave.requests,
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/leave/requests", {
          params: { query: { mine: true, cursor: pageParam ?? undefined, limit: REQUESTS_PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}

/** What a request for `range` would cost, worked out by the API without saving anything; nothing while there is no range. */
export function previewOptions(range: LeaveRange | null) {
  return queryOptions({
    queryKey: queryKeys.leave.preview(range ?? {}),
    queryFn: range === null ? skipToken : ({ signal }) => unwrap(api.POST("/leave/requests/preview", { body: range, signal })),
    // While the next preview loads, the last one stays on screen instead of flashing away.
    placeholderData: keepPreviousData,
    staleTime: 0,
  });
}
