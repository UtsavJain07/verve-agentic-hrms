import type { Topic } from "@/lib/api/types";

/** What each kind of notification (and its email) is about, in a few words. */
export const TOPIC_LABELS: Record<Topic, string> = {
  "leave.requested": "Leave requested",
  "leave.decided": "Leave decided",
  "leave.cancelled": "Leave cancelled",
  "leave.withdrawn": "Leave shortened",
  "regularisation.requested": "Correction requested",
  "regularisation.decided": "Correction decided",
  "approval.reminder": "Approval reminder",
  "employee.exited": "Someone left",
  // Never shown: it only starts the payroll job.
  "payroll.compute_requested": "Payroll compute requested",
  "payroll.computed": "Payroll computed",
  "payroll.review_requested": "Payroll review requested",
  "payroll.decided": "Payroll decided",
  "payslip.released": "Payslip released",
  "bank_change.requested": "Bank change requested",
  "bank_change.decided": "Bank change decided",
  "review.self_submitted": "Self-review submitted",
  "review.completed": "Review completed",
  "announcement.published": "Announcement published",
};
