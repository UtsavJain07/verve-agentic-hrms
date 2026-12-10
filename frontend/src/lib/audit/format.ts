import type { AuditEvent, AuditVerifyResult } from "@/lib/api/types";

/*
 * The audit log in words: event times, what an event changed, and the
 * verdict of a hash-chain check. Kept free of React so every rule can be
 * unit tested on its own.
 */

export type Channel = AuditEvent["channel"];

/** Where a change came from, as people say it. */
export const CHANNEL_LABELS: Record<Channel, string> = {
  ui: "Web app",
  agent: "AI agent",
  mcp: "MCP client",
  system: "System",
};

/** The kinds of things the API writes events about, for the filter. */
export const ENTITY_TYPES = ["employee", "employee_private", "compensation", "department", "location", "user", "seed"] as const;

const ENTITY_LABELS: Record<string, string> = {
  employee: "Employee",
  employee_private: "Private record",
  compensation: "Pay",
  department: "Department",
  location: "Office",
  user: "User",
  seed: "Demo data",
};

/** Things whose id is a person's employee id, so the log can link to their profile. */
const ABOUT_A_PERSON = new Set(["employee", "employee_private", "compensation"]);

/** The actions the API records, for the filter (the API matches an action exactly). */
export const AUDIT_ACTIONS = [
  "auth.login",
  "auth.login_failed",
  "auth.logout",
  "auth.refresh_reused",
  "compensation.break_glass_read",
  "department.created",
  "department.updated",
  "employee.created",
  "employee.exited",
  "employee.promoted",
  "employee.transferred",
  "employee.updated",
  "employee_private.updated",
  "location.created",
  "seed.generated",
  "user.created",
  "user.password_changed",
  "user.password_set",
  "user.sessions_revoked",
  "user.updated",
] as const;

const EVENT_TIME = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });

/** "10 Dec 2026, 4:22 am", in the browser's own time zone. */
export function formatEventTime(timestamp: string): string {
  const instant = Date.parse(timestamp);
  return Number.isNaN(instant) ? timestamp : EVENT_TIME.format(instant);
}

/** "first_name" → "First name", "manager_id" → "Manager ID". */
export function humanizeKey(key: string): string {
  const words = key.split("_").filter(Boolean);
  const text = words.map((word) => (word === "id" ? "ID" : word)).join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "employee_private" → "Private record"; kinds the web app does not know yet are humanized. */
export function entityLabel(type: string): string {
  return ENTITY_LABELS[type] ?? humanizeKey(type);
}

/** The profile an event is about, or null when it is not about a person. */
export function profileHref(event: Pick<AuditEvent, "entity_type" | "entity_id">): string | null {
  return event.entity_id && ABOUT_A_PERSON.has(event.entity_type) ? `/app/people/${event.entity_id}` : null;
}

/** A logged value as text: "empty" for nothing, Yes/No for flags, lists joined, anything else as compact JSON. */
export function formatAuditValue(value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "empty";
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
  }
  if (typeof value === "string" || typeof value === "number") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value.length === 0 ? "empty" : value.map((item) => formatAuditValue(item)).join(", ");
  }
  return JSON.stringify(value);
}

export interface FieldChange {
  field: string;
  label: string;
  /** The value before, or null when the event does not mention one (a creation has no before). */
  before: string | null;
  /** The value after, or null when the event does not mention one. */
  after: string | null;
}

/**
 * What an event changed, field by field: every key of `before` and `after`
 * once, in alphabetical order so the same event always reads the same way.
 */
export function fieldChanges(
  before: Record<string, unknown> | null,
  after: Record<string, unknown> | null,
): FieldChange[] {
  const fields = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])].sort();
  return fields.map((field) => ({
    field,
    label: humanizeKey(field),
    before: before && field in before ? formatAuditValue(before[field]) : null,
    after: after && field in after ? formatAuditValue(after[field]) : null,
  }));
}

/** Why a chain check fails, for each reason the API gives. */
const VERIFY_REASONS: Record<string, string> = {
  "hash mismatch": "Its contents were changed after it was written, so they no longer match its hash.",
  "broken link": "The event before it was changed or replaced, so the link between the two no longer holds.",
  "missing event": "An event before it was deleted, leaving a gap in the chain.",
  "unchained event": "It was never added to the chain, so nothing vouches for it.",
};

/** One plain sentence for a failure reason. */
export function verifyReasonText(reason: string | null): string {
  return (reason && VERIFY_REASONS[reason]) ?? "It does not match the chain.";
}

export interface ChainVerdict {
  ok: boolean;
  headline: string;
  detail: string;
}

/** The result of a chain check in words: the headline for the badge and a sentence or two below it. */
export function chainVerdict(result: AuditVerifyResult): ChainVerdict {
  const checkedAt = formatEventTime(result.verified_at);
  const events = `${result.checked} ${result.checked === 1 ? "event" : "events"}`;
  if (result.ok) {
    let finding = `All ${events} are unchanged and linked in order.`;
    if (result.checked === 0) {
      finding = "There are no events to check yet.";
    } else if (result.checked === 1) {
      finding = "The only event is unchanged.";
    }
    return { ok: true, headline: "Chain intact", detail: `${finding} Checked ${checkedAt}.` };
  }
  const which = result.first_broken_seq === null ? "An event" : `Event #${result.first_broken_seq}`;
  return {
    ok: false,
    headline: "Chain broken",
    detail: `${which} fails the check. ${verifyReasonText(result.reason)} ${events} checked ${checkedAt}.`,
  };
}

/**
 * Which of `tileCount` tiles stands for the first broken event, roughly where
 * it sits in the chain; null when the chain is intact.
 */
export function brokenTileIndex(result: AuditVerifyResult, tileCount: number): number | null {
  if (result.ok) {
    return null;
  }
  if (result.first_broken_seq === null || result.checked <= 0) {
    return tileCount - 1;
  }
  const share = (result.first_broken_seq - 1) / result.checked;
  return Math.min(tileCount - 1, Math.max(0, Math.floor(share * tileCount)));
}
