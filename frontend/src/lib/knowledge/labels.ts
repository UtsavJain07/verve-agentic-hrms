import type { DocumentCategory, IngestStatus, VersionStatus } from "./types";

/*
 * How the knowledge pages name things. Each state has words and a tone; the
 * components add an icon, so no state is ever told by colour alone.
 */

export type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

/** The categories in the order the library's filter offers them. */
export const CATEGORIES: readonly DocumentCategory[] = [
  "leave",
  "attendance",
  "remote_work",
  "travel_expense",
  "conduct",
  "benefits",
  "payroll",
  "it_security",
  "on_call",
  "management",
  "compensation",
  "office",
  "onboarding",
  "general",
];

export const CATEGORY_LABELS: Record<DocumentCategory, string> = {
  leave: "Leave",
  attendance: "Attendance",
  remote_work: "Remote work",
  travel_expense: "Travel and expenses",
  conduct: "Conduct",
  benefits: "Benefits",
  payroll: "Payroll",
  it_security: "IT and security",
  on_call: "On-call",
  management: "Management",
  compensation: "Compensation",
  office: "Offices",
  onboarding: "Onboarding",
  general: "General",
};

export const VERSION_STATUS: Record<VersionStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "brand" },
  published: { label: "Published", tone: "success" },
  superseded: { label: "Superseded", tone: "neutral" },
  archived: { label: "Archived", tone: "neutral" },
};

/** Whether a version's file is still being read: its passages are not all there yet. */
export function isReading(status: IngestStatus): boolean {
  return status === "queued" || status === "parsing" || status === "chunking" || status === "embedding";
}

/** Where a draft stands, in a word or two, for its badge. */
export function draftState(status: IngestStatus): { label: string; tone: Tone } {
  if (status === "indexed") {
    return { label: "Ready to publish", tone: "success" };
  }
  if (status === "failed") {
    return { label: "Failed", tone: "danger" };
  }
  return { label: "Reading…", tone: "brand" };
}

const COUNT = new Intl.NumberFormat("en-IN");

/** "1 passage", "1,204 passages". */
export function passagesText(count: number): string {
  return `${COUNT.format(count)} ${count === 1 ? "passage" : "passages"}`;
}

/** A number as the pages write counts: "1,204". */
export function formatCount(value: number): string {
  return COUNT.format(value);
}
