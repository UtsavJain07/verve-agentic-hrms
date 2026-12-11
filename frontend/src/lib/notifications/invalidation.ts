import type { QueryKey } from "@tanstack/react-query";

import { queryKeys } from "@/lib/api/query-keys";
import type { Topic } from "@/lib/api/types";

/*
 * Which cached data a notification makes stale. When one arrives, these
 * queries are fetched again, so an open inbox shows a new request and an
 * open leave page shows a new balance without a reload.
 */

const LEAVE: readonly QueryKey[] = [queryKeys.leave.all, ["availability"], queryKeys.approvals.all];
const ATTENDANCE: readonly QueryKey[] = [queryKeys.attendance.all, queryKeys.approvals.all];

const STALE_AFTER: Record<Topic, readonly QueryKey[]> = {
  "leave.requested": LEAVE,
  "leave.decided": LEAVE,
  "leave.cancelled": LEAVE,
  "leave.withdrawn": LEAVE,
  "regularisation.requested": ATTENDANCE,
  "regularisation.decided": ATTENDANCE,
  "approval.reminder": [queryKeys.approvals.all],
  "employee.exited": [queryKeys.people.all, queryKeys.org.all, queryKeys.approvals.all],
};

/** The query keys to refetch after a notification of `kind`; the notification list itself always. */
export function invalidationsFor(kind: Topic): QueryKey[] {
  return [queryKeys.notifications.all, ...STALE_AFTER[kind]];
}

/** After a reconnection, anything could have changed while the stream was away. */
export const RESYNC_KEYS: readonly QueryKey[] = [
  queryKeys.notifications.all,
  queryKeys.approvals.all,
  queryKeys.leave.all,
  ["availability"],
  queryKeys.attendance.all,
];
