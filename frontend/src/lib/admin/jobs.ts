import type { JobStatus } from "@/lib/api/types";

/*
 * The background jobs list: how statuses read, and which filters the page
 * offers. Failed jobs come first, because they are what an admin acts on.
 */

export const JOB_STATUS_LABELS: Record<JobStatus, string> = {
  todo: "Waiting",
  doing: "Running",
  succeeded: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
  aborting: "Stopping",
  aborted: "Stopped",
};

export const JOB_STATUS_TONES: Record<JobStatus, "neutral" | "brand" | "success" | "danger"> = {
  todo: "neutral",
  doing: "brand",
  succeeded: "success",
  failed: "danger",
  cancelled: "neutral",
  aborting: "neutral",
  aborted: "neutral",
};

/** The filters, in the order shown; "all" lists every job. */
export const JOB_FILTERS = ["failed", "todo", "doing", "succeeded", "all"] as const;
export type JobFilter = (typeof JOB_FILTERS)[number];

export const JOB_FILTER_LABELS: Record<JobFilter, string> = {
  failed: "Failed",
  todo: "Waiting",
  doing: "Running",
  succeeded: "Done",
  all: "All",
};

/** The filter a query string asks for; failed jobs when it names none (or one that does not exist). */
export function jobFilterOf(value: unknown): JobFilter {
  return JOB_FILTERS.find((filter) => filter === value) ?? "failed";
}

/** "verve.jobs.deliver_email" → "deliver_email": the part of a task name that says what it does. */
export function taskName(task: string): string {
  return task.slice(task.lastIndexOf(".") + 1);
}
