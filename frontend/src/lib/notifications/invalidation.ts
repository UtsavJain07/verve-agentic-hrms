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
const PAYROLL: readonly QueryKey[] = [queryKeys.payroll.all, queryKeys.approvals.all];
// The private record that shows the bank account is read on the server, with the profile page.
const BANK_CHANGE: readonly QueryKey[] = [queryKeys.approvals.all, queryKeys.bankChanges];
const REVIEWS: readonly QueryKey[] = [queryKeys.performance.allReviews];

const STALE_AFTER: Record<Topic, readonly QueryKey[]> = {
  "leave.requested": LEAVE,
  "leave.decided": LEAVE,
  "leave.cancelled": LEAVE,
  "leave.withdrawn": LEAVE,
  "regularisation.requested": ATTENDANCE,
  "regularisation.decided": ATTENDANCE,
  "approval.reminder": [queryKeys.approvals.all],
  "employee.exited": [queryKeys.people.all, queryKeys.org.all, queryKeys.approvals.all],
  // Only starts the payroll job: it never arrives as a notification.
  "payroll.compute_requested": [],
  "payroll.computed": PAYROLL,
  "payroll.review_requested": PAYROLL,
  "payroll.decided": PAYROLL,
  "payslip.released": [queryKeys.payslips.all],
  "bank_change.requested": BANK_CHANGE,
  "bank_change.decided": BANK_CHANGE,
  "review.self_submitted": REVIEWS,
  "review.completed": REVIEWS,
  "announcement.published": [queryKeys.announcements.all],
};

/** The query keys to refetch after a notification of `kind`; the notification list itself always. */
export function invalidationsFor(kind: Topic): QueryKey[] {
  return [queryKeys.notifications.all, ...STALE_AFTER[kind]];
}

/**
 * After a reconnection, anything could have changed while the stream was
 * away, a payroll run's progress included.
 */
export const RESYNC_KEYS: readonly QueryKey[] = [
  queryKeys.notifications.all,
  queryKeys.approvals.all,
  queryKeys.leave.all,
  ["availability"],
  queryKeys.attendance.all,
  queryKeys.payroll.all,
  queryKeys.payslips.all,
  queryKeys.bankChanges,
  queryKeys.performance.allReviews,
  queryKeys.announcements.all,
];

/** The query key to refetch when a payroll run moves on: the run, with its summary and lists. */
export function payrollProgressInvalidation(runId: string): QueryKey {
  return queryKeys.payroll.run(runId);
}
