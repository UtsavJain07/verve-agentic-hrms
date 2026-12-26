import * as z from "zod/mini";

import type { Topic } from "@/lib/api/types";

/*
 * The events the notification stream sends, checked with a schema before
 * anything reads them. Zod's "mini" build keeps this small enough for code
 * that every app page loads in the background.
 */

/**
 * Every topic, in the API's order. Each is a kind of notification except
 * `payroll.compute_requested`, which only starts the payroll job,
 * `resume.uploaded`, which only starts reading the resume's text,
 * `document.uploaded`, which only starts reading a policy, and
 * `screening.requested` and `fairness_audit.requested`, which only start
 * screening resumes and a fairness audit.
 */
export const TOPICS = [
  "leave.requested",
  "leave.decided",
  "leave.cancelled",
  "leave.withdrawn",
  "regularisation.requested",
  "regularisation.decided",
  "approval.reminder",
  "employee.exited",
  "payroll.compute_requested",
  "payroll.computed",
  "payroll.review_requested",
  "payroll.decided",
  "payslip.released",
  "bank_change.requested",
  "bank_change.decided",
  "review.self_submitted",
  "review.completed",
  "announcement.published",
  "requisition.requested",
  "requisition.decided",
  "application.received",
  "interview.scheduled",
  "interview.cancelled",
  "scorecard.submitted",
  "resume.uploaded",
  "offer.sent",
  "offer.decided",
  "application.hired",
  "checklist.created",
  "checklist.task_overdue",
  "document.uploaded",
  "document.ingested",
  "screening.requested",
  "fairness_audit.requested",
] as const satisfies readonly Topic[];

// Fails to compile when the API gains a kind this list does not have yet.
type MissingTopic = Exclude<Topic, (typeof TOPICS)[number]>;
export const ALL_TOPICS_LISTED: [MissingTopic] extends [never] ? true : never = true;

/** The data of a `notification` event. */
export const streamNotificationSchema = z.object({
  id: z.string(),
  kind: z.enum(TOPICS),
  title: z.string(),
  link: z.nullable(z.string()),
  created_at: z.string(),
  /** How many notifications are unread now, for the badge. */
  unread: z.number(),
});

export type StreamNotification = z.infer<typeof streamNotificationSchema>;

/** The event that says a payroll run moved on while it computes. */
export const PAYROLL_PROGRESS_EVENT = "payroll.progress";

/** The data of a `payroll.progress` event: only the run's id; the page fetches the run itself. */
export const payrollProgressSchema = z.object({ run_id: z.string() });

export type PayrollProgress = z.infer<typeof payrollProgressSchema>;

/** The event that says a policy version moved on while it is read: parsed, cut into passages, embedded, indexed. */
export const KNOWLEDGE_PROGRESS_EVENT = "knowledge.progress";

/** The data of a `knowledge.progress` event: only the version's id; the page fetches the version itself. */
export const knowledgeProgressSchema = z.object({ version_id: z.string() });

export type KnowledgeProgress = z.infer<typeof knowledgeProgressSchema>;

/** `data` read with `schema`, or null when it is not JSON of that shape. */
function parseWith<T>(schema: z.ZodMiniType<T>, data: string): T | null {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return null;
  }
  const result = schema.safeParse(value);
  return result.success ? result.data : null;
}

/** The notification in an event's data, or null when the data is not one. */
export function parseStreamNotification(data: string): StreamNotification | null {
  return parseWith(streamNotificationSchema, data);
}

/** The progress in a `payroll.progress` event's data, or null when the data is not one. */
export function parsePayrollProgress(data: string): PayrollProgress | null {
  return parseWith(payrollProgressSchema, data);
}

/** The progress in a `knowledge.progress` event's data, or null when the data is not one. */
export function parseKnowledgeProgress(data: string): KnowledgeProgress | null {
  return parseWith(knowledgeProgressSchema, data);
}
