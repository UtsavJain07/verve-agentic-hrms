import { Activity, Banknote, Briefcase, CalendarDays, LayoutGrid, Stamp, Users, type LucideIcon } from "lucide-react";

export interface NavLink {
  href: string;
  label: string;
  icon: LucideIcon;
}

/** Pages that exist today, in the order they appear in the sidebar. */
export const PRIMARY_NAV: readonly NavLink[] = [
  { href: "/app", label: "Overview", icon: LayoutGrid },
  { href: "/status", label: "System status", icon: Activity },
];

export interface UpcomingArea {
  label: string;
  /** One line on what the area will do. */
  summary: string;
  /** Omitted for Vera, who is drawn with the lapis agent mark instead of an icon. */
  icon?: LucideIcon;
}

/** Areas still being built. They are listed as text, never as links. */
export const UPCOMING_AREAS: readonly UpcomingArea[] = [
  { label: "People", summary: "Profiles, teams and reporting lines, with an audit trail.", icon: Users },
  { label: "Time and leave", summary: "Attendance, leave balances and requests.", icon: CalendarDays },
  { label: "Approvals", summary: "One inbox for every decision that needs a person.", icon: Stamp },
  { label: "Payroll", summary: "Rule-driven pay runs that a second person signs off.", icon: Banknote },
  { label: "Recruiting", summary: "Openings, a hiring pipeline, interviews and offers.", icon: Briefcase },
  { label: "Vera", summary: "The AI copilot: it proposes, explains its reasons and waits for approval." },
];

export function isActivePath(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

/** The label of the page at `pathname`, for the topbar. */
export function pageLabel(pathname: string): string | undefined {
  return PRIMARY_NAV.find((item) => isActivePath(pathname, item.href))?.label;
}
