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
  "requisition.requested": "Job opening requested",
  "requisition.decided": "Job opening decided",
  "application.received": "Application received",
  "interview.scheduled": "Interview scheduled",
  "interview.cancelled": "Interview cancelled",
  "scorecard.submitted": "Scorecard submitted",
  // Never shown: it only starts reading the resume's text.
  "resume.uploaded": "Resume uploaded",
  "offer.sent": "Offer sent",
  "offer.decided": "Offer decided",
  "application.hired": "Candidate hired",
  "checklist.created": "Checklist started",
  "checklist.task_overdue": "Checklist tasks overdue",
  // Never shown: it only starts reading the policy.
  "document.uploaded": "Policy uploaded",
  "document.ingested": "Policy processed",
  // Never shown: they only start screening resumes and a fairness audit.
  "screening.requested": "Screening requested",
  "fairness_audit.requested": "Fairness audit requested",
};
