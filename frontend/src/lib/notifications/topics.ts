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
};
