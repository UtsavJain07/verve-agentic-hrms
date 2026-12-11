import { infiniteQueryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

/** Notifications per page of the drawer. */
export const NOTIFICATIONS_PAGE_SIZE = 20;

/** The signed-in person's notifications, newest first, a page at a time. */
export function notificationsOptions() {
  return infiniteQueryOptions({
    queryKey: queryKeys.notifications.list,
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/notifications", {
          params: { query: { cursor: pageParam ?? undefined, limit: NOTIFICATIONS_PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}
