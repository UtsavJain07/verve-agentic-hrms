import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

import { ACTIVITY_POLL_MS } from "./activity";

/**
 * Your MCP clients' recent calls, newest first, read again every 5 seconds
 * while the page is in view. A hidden tab stops asking (TanStack Query skips
 * interval refetches in the background) and catches up when shown again.
 */
export function activityOptions() {
  return queryOptions({
    queryKey: queryKeys.aiConnections.activity(),
    queryFn: () => unwrap(api.GET("/me/mcp/activity")),
    refetchInterval: ACTIVITY_POLL_MS,
    refetchIntervalInBackground: false,
  });
}
