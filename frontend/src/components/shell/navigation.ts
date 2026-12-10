import {
  Activity,
  Banknote,
  Briefcase,
  Building2,
  CalendarDays,
  LayoutGrid,
  Network,
  ScrollText,
  Stamp,
  UserCog,
  Users,
  type LucideIcon,
} from "lucide-react";

import type { Permission } from "@/lib/api/types";
import { can, type Viewer } from "@/lib/session/viewer";

export interface NavLink {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Shown only to viewers whose role grants this permission. */
  requires?: Permission;
  /** Active only on this exact path, not on the pages below it. */
  exact?: boolean;
}

/** The pages everyone signed in can use, in sidebar order. */
export const WORKSPACE_NAV: readonly NavLink[] = [
  { href: "/app", label: "Command Center", icon: LayoutGrid, exact: true },
  { href: "/app/people", label: "People", icon: Users },
  { href: "/app/org", label: "Org chart", icon: Network },
  { href: "/app/departments", label: "Departments", icon: Building2 },
];

/**
 * Pages for some roles only: the audit log for HR and admins, user
 * management for admins. Hiding a link is a courtesy, not the protection:
 * the API refuses these requests from anyone else, and the pages say so.
 */
export const ADMIN_NAV: readonly NavLink[] = [
  { href: "/app/admin/audit", label: "Audit log", icon: ScrollText, requires: "audit.read" },
  { href: "/app/admin/users", label: "Users and roles", icon: UserCog, requires: "admin.users" },
];

export const SYSTEM_NAV: readonly NavLink[] = [{ href: "/status", label: "System status", icon: Activity }];

/** The links in `links` that `viewer` may use. */
export function visibleTo(viewer: Viewer, links: readonly NavLink[]): NavLink[] {
  return links.filter((link) => link.requires === undefined || can(viewer, link.requires));
}

export interface UpcomingArea {
  label: string;
  /** One line on what the area will do. */
  summary: string;
  /** Omitted for Vera, who is drawn with the lapis agent mark instead of an icon. */
  icon?: LucideIcon;
}

/** Areas still being built. They are listed as text, never as links. */
export const UPCOMING_AREAS: readonly UpcomingArea[] = [
  { label: "Time and leave", summary: "Attendance, leave balances and requests.", icon: CalendarDays },
  { label: "Approvals", summary: "One inbox for every decision that needs a person.", icon: Stamp },
  { label: "Payroll", summary: "Rule-driven pay runs that a second person signs off.", icon: Banknote },
  { label: "Recruiting", summary: "Openings, a hiring pipeline, interviews and offers.", icon: Briefcase },
  { label: "Vera", summary: "The AI copilot: it proposes, explains its reasons and waits for approval." },
];

export function isActiveLink(pathname: string, link: Pick<NavLink, "href" | "exact">): boolean {
  return pathname === link.href || (!link.exact && pathname.startsWith(`${link.href}/`));
}

/** Labels for pages that are not in the navigation themselves. */
const SUBPAGE_LABELS: ReadonlyArray<{ prefix: string; label: string }> = [
  { prefix: "/app/people/mosaic", label: "Mosaic" },
  { prefix: "/app/people/", label: "Profile" },
];

/** The breadcrumb trail for the page at `pathname`, for the topbar. */
export function breadcrumbFor(pathname: string): string[] {
  const links = [...WORKSPACE_NAV, ...ADMIN_NAV, ...SYSTEM_NAV];
  const section = links.find((link) => isActiveLink(pathname, link));
  const subpage = SUBPAGE_LABELS.find(({ prefix }) => pathname.startsWith(prefix));
  return [section?.label, subpage?.label].filter((label): label is string => label !== undefined);
}
