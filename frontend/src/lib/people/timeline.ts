import { humanizeKey } from "@/lib/audit/format";

/*
 * A person's timeline is the audit log filtered to them. Each kind of event
 * gets a title in plain words; kinds this web app does not know yet still
 * read sensibly ("Badge printed" for "employee.badge_printed").
 */

const TITLES: Record<string, string> = {
  "employee.created": "Joined the company",
  "employee.updated": "Details corrected",
  "employee.transferred": "Moved to a new role",
  "employee.promoted": "Promoted",
  "employee.demoted": "Moved to a lower grade",
  "employee.exited": "Leaving date set",
  "employee.exit_completed": "Left the company",
  "employee.bank_changed": "Bank account changed",
  "employee_private.updated": "Private details updated",
  "compensation.created": "Pay revised",
  "compensation.break_glass_read": "Pay read by an admin, with a reason",
  "payslip.break_glass_read": "Payslip read by an admin, with a reason",
  "leave_balance.adjusted": "Leave balance adjusted by HR",
  "user.created": "Sign-in created",
  "user.updated": "Sign-in changed",
  "user.password_set": "Password set",
  "user.password_changed": "Password changed",
  "user.sessions_revoked": "Signed out everywhere",
  "notification_preferences.updated": "Notification settings changed",
  "auth.login": "Signed in",
  "auth.logout": "Signed out",
  "auth.login_failed": "Sign-in failed",
  "auth.refresh_reused": "A used session token came back (it was blocked)",
};

/** "employee.promoted" → "Promoted". */
export function eventTitle(action: string): string {
  const known = TITLES[action];
  if (known) {
    return known;
  }
  const [, verb = action] = action.split(".");
  return humanizeKey(verb);
}

/** The broad kind of an event, which picks its icon. */
export type EventKind = "job" | "record" | "access" | "pay";

/** Events about pay, and about where it goes. */
const PAY_EVENTS = new Set(["employee.bank_changed"]);
/** Events that correct or add to a person's records rather than change their job. */
const RECORD_EVENTS = new Set(["employee.updated", "leave_balance.adjusted", "notification_preferences.updated"]);

/** Which kind an event is: pay first, then corrections to records, then job changes; the rest is about access. */
export function eventKind(action: string): EventKind {
  if (PAY_EVENTS.has(action) || action.startsWith("compensation.") || action.startsWith("payslip.")) {
    return "pay";
  }
  if (RECORD_EVENTS.has(action) || action.startsWith("employee_private.")) {
    return "record";
  }
  if (action.startsWith("employee.")) {
    return "job";
  }
  return "access";
}

/* Server-rendered times use the company's time zone: the offices are all in India. */
const COMPANY_TIME = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Kolkata",
});

/** "10 Dec 2026, 4:22 pm IST". */
export function formatCompanyTime(timestamp: string): string {
  const instant = Date.parse(timestamp);
  return Number.isNaN(instant) ? timestamp : `${COMPANY_TIME.format(instant)} IST`;
}
