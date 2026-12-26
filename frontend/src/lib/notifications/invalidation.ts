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
const REQUISITION: readonly QueryKey[] = [queryKeys.approvals.all, queryKeys.recruiting.allRequisitions];
// Each application's interviews are in this group too.
const INTERVIEW: readonly QueryKey[] = [queryKeys.recruiting.allInterviews];
// A board's cards carry the offer's status.
const OFFER: readonly QueryKey[] = [queryKeys.recruiting.allOffers, queryKeys.recruiting.allPipelines];
const CHECKLIST: readonly QueryKey[] = [queryKeys.onboarding.all];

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
  "requisition.requested": REQUISITION,
  "requisition.decided": REQUISITION,
  // The jobs list counts candidates per stage. A notification does not say which job it is about,
  // so every board is marked stale and the one on screen fetches again: the card arrives on its own.
  "application.received": [queryKeys.recruiting.allRequisitions, queryKeys.recruiting.allPipelines],
  "interview.scheduled": INTERVIEW,
  "interview.cancelled": INTERVIEW,
  // A board's cards count the scorecards.
  "scorecard.submitted": [queryKeys.recruiting.allScorecards, queryKeys.recruiting.allPipelines],
  // Only starts reading the resume's text: it never arrives as a notification.
  "resume.uploaded": [],
  "offer.sent": OFFER,
  "offer.decided": OFFER,
  // The new person joins the directory, and their onboarding checklist starts.
  "application.hired": [
    queryKeys.recruiting.allPipelines,
    queryKeys.recruiting.allRequisitions,
    queryKeys.people.all,
    queryKeys.onboarding.all,
  ],
  "checklist.created": CHECKLIST,
  "checklist.task_overdue": CHECKLIST,
  // Only starts reading the policy: it never arrives as a notification.
  "document.uploaded": [],
  // The library shows whether a draft is ready. The notification names its version only in its
  // link, so every version is marked stale and the one on screen fetches again.
  "document.ingested": [queryKeys.knowledge.allDocuments, queryKeys.knowledge.allVersions],
  // Only start the screening and audit jobs: they never arrive as notifications.
  "screening.requested": [],
  "fairness_audit.requested": [],
};

/** The query keys to refetch after a notification of `kind`; the notification list itself always. */
export function invalidationsFor(kind: Topic): QueryKey[] {
  return [queryKeys.notifications.all, ...STALE_AFTER[kind]];
}

/**
 * After a reconnection, anything could have changed while the stream was
 * away, a payroll run's or a policy version's progress included.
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
  queryKeys.recruiting.all,
  queryKeys.onboarding.all,
  // Policies and their versions, but not the playground's searches: each search spends model calls.
  queryKeys.knowledge.allDocuments,
  queryKeys.knowledge.allVersions,
];

/** The query key to refetch when a payroll run moves on: the run, with its summary and lists. */
export function payrollProgressInvalidation(runId: string): QueryKey {
  return queryKeys.payroll.run(runId);
}

/** The query key to refetch when a policy version moves on: the version, with its text and passages. */
export function knowledgeProgressInvalidation(versionId: string): QueryKey {
  return queryKeys.knowledge.version(versionId);
}
