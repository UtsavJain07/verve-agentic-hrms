import {
  Activity,
  Banknote,
  BookOpen,
  Briefcase,
  Building2,
  CalendarClock,
  CalendarDays,
  ChartColumn,
  ClipboardCheck,
  Clock,
  Gauge,
  LayoutGrid,
  ListChecks,
  Mail,
  Megaphone,
  MessageCircleQuestionMark,
  Network,
  Receipt,
  ScanSearch,
  ScrollText,
  Stamp,
  Target,
  UserCog,
  Users,
  type LucideIcon,
} from "lucide-react";

import type { Permission } from "@/lib/api/types";
import { can, type Viewer } from "@/lib/session/viewer";

interface NavLinkFields {
  href: string;
  label: string;
  /** Shown only to viewers whose role grants this permission. */
  requires?: Permission;
  /** Active only on this exact path, not on the pages below it. */
  exact?: boolean;
}

/** A link drawn with an icon beside its label. */
interface IconLink extends NavLinkFields {
  icon: LucideIcon;
  mark?: undefined;
}

/** Vera's link, drawn with the lapis agent mark in place of an icon: lapis labels Vera and nothing else. */
interface MarkLink extends NavLinkFields {
  mark: "agent";
  icon?: undefined;
}

/** A navigation link: each one has either an icon or a mark, never both and never neither. */
export type NavLink = IconLink | MarkLink;

const HOME: NavLink = { href: "/app", label: "Command Center", icon: LayoutGrid, exact: true };
const VERA: NavLink = { href: "/app/vera", label: "Vera", mark: "agent" };
const PEOPLE: NavLink = { href: "/app/people", label: "People", icon: Users };
const ATTENDANCE: NavLink = { href: "/app/attendance", label: "Attendance", icon: Clock };
const LEAVE: NavLink = { href: "/app/leave", label: "Leave", icon: CalendarDays };

/**
 * The workspace's pages, in sidebar order. Vera, the AI copilot, sits right
 * below the Command Center. Analytics is for the people who may question the
 * company's data (managers, HR and admins); the rest are everyone's.
 */
export const WORKSPACE_NAV: readonly NavLink[] = [
  HOME,
  VERA,
  PEOPLE,
  { href: "/app/org", label: "Org chart", icon: Network },
  { href: "/app/departments", label: "Departments", icon: Building2 },
  { href: "/app/analytics", label: "Analytics", icon: ChartColumn, requires: "analytics.query" },
];

/**
 * Attendance, leave and the approvals inbox are everyone's: people who decide
 * find their team's requests there, and everyone finds what Vera proposed for
 * them, which waits for their own approval.
 */
export const TIME_NAV: readonly NavLink[] = [
  ATTENDANCE,
  LEAVE,
  { href: "/app/approvals", label: "Approvals", icon: Stamp },
];

/** Everyone's payslips; the payroll runs belong to the people who run them. */
export const PAY_NAV: readonly NavLink[] = [
  { href: "/app/payslips", label: "Payslips", icon: Receipt },
  { href: "/app/payroll", label: "Payroll", icon: Banknote, requires: "payroll.run" },
];

/** Goals, reviews and the 9-box, and the company's announcements: everyone's. */
export const GROWTH_NAV: readonly NavLink[] = [
  { href: "/app/performance", label: "Performance", icon: Target },
  { href: "/app/announcements", label: "Announcements", icon: Megaphone },
];

/**
 * Jobs and their pipelines for the people who hire. Interviews and onboarding
 * are everyone's: any employee may sit on an interview panel, and every new
 * person gets an onboarding checklist.
 */
export const HIRING_NAV: readonly NavLink[] = [
  { href: "/app/recruiting", label: "Recruiting", icon: Briefcase, requires: "recruiting.read" },
  { href: "/app/recruiting/interviews", label: "Interviews", icon: CalendarClock },
  { href: "/app/onboarding", label: "Onboarding", icon: ClipboardCheck },
];

/**
 * The company's policies, and answers to questions about them with their
 * sources: everyone's, each person seeing only the policies meant for them.
 * The search playground, which shows how each step of a search ranked the
 * passages, belongs to the people who manage the policies.
 */
export const KNOWLEDGE_NAV: readonly NavLink[] = [
  { href: "/app/knowledge", label: "Policies", icon: BookOpen },
  { href: "/app/knowledge/ask", label: "Ask policies", icon: MessageCircleQuestionMark },
  { href: "/app/knowledge/playground", label: "Search playground", icon: ScanSearch, requires: "knowledge.manage" },
];

/**
 * Pages for some roles only: the audit log, the AI usage and its quality for HR and
 * admins, user management, the email outbox and the background jobs for
 * admins. Hiding a link is a courtesy, not the protection: the API refuses
 * these requests from anyone else, and the pages say so.
 */
export const ADMIN_NAV: readonly NavLink[] = [
  { href: "/app/admin/audit", label: "Audit log", icon: ScrollText, requires: "audit.read" },
  { href: "/app/admin/users", label: "Users and roles", icon: UserCog, requires: "admin.users" },
  { href: "/app/admin/emails", label: "Email outbox", icon: Mail, requires: "admin.emails" },
  { href: "/app/admin/jobs", label: "Background jobs", icon: ListChecks, requires: "admin.jobs" },
  { href: "/app/admin/ai-usage", label: "AI usage", icon: Gauge, requires: "ai.quality.read" },
  { href: "/app/admin/quality", label: "Quality", icon: Target, requires: "ai.quality.read" },
];

export const SYSTEM_NAV: readonly NavLink[] = [{ href: "/status", label: "System status", icon: Activity }];

/** The four pages on the phone's bottom bar; the rest are in the account menu there. */
export const BOTTOM_NAV: readonly NavLink[] = [HOME, PEOPLE, ATTENDANCE, LEAVE];

/** The links in `links` that `viewer` may use. */
export function visibleTo(viewer: Viewer, links: readonly NavLink[]): NavLink[] {
  return links.filter((link) => link.requires === undefined || can(viewer, link.requires));
}

/** The links of `links` that need no permission, for the first paint before the viewer is known. */
export function openToAll(links: readonly NavLink[]): NavLink[] {
  return links.filter((link) => link.requires === undefined);
}

export interface UpcomingArea {
  label: string;
  /** One line on what the area will do. */
  summary: string;
  /** Omitted for an area of Vera's, which is drawn with the lapis agent mark instead of an icon. */
  icon?: LucideIcon;
}

/**
 * Areas still being built. They are listed as text, never as links, and the
 * sidebar hides the list while it is empty.
 */
export const UPCOMING_AREAS: readonly UpcomingArea[] = [];

export function isActiveLink(pathname: string, link: Pick<NavLink, "href" | "exact">): boolean {
  return pathname === link.href || (!link.exact && pathname.startsWith(`${link.href}/`));
}

/** Every sidebar link, in sidebar order. */
const SIDEBAR_LINKS: readonly NavLink[] = [
  ...WORKSPACE_NAV,
  ...TIME_NAV,
  ...PAY_NAV,
  ...GROWTH_NAV,
  ...HIRING_NAV,
  ...KNOWLEDGE_NAV,
  ...ADMIN_NAV,
  ...SYSTEM_NAV,
];

/**
 * The sidebar link of the page at `pathname`, or undefined outside the app's
 * sections. One address can sit below two links, and the longer link is the
 * closer one: /app/recruiting/interviews belongs to Interviews, not to
 * Recruiting.
 */
export function currentLink(pathname: string): NavLink | undefined {
  const matches = SIDEBAR_LINKS.filter((link) => isActiveLink(pathname, link));
  return matches.sort((a, b) => b.href.length - a.href.length)[0];
}

/**
 * Labels for pages that are not in the navigation themselves. The first
 * prefix that matches and lies below the page's own link wins, so a link
 * below another one keeps its own name: /app/knowledge/ask is Ask policies,
 * not a document. A `*` in a prefix stands for any one part of the address,
 * such as the id in a job's tabs.
 */
const SUBPAGE_LABELS: ReadonlyArray<{ prefix: string; label: string }> = [
  // One run's page comes before the list, because its address starts with the list's.
  { prefix: "/app/vera/runs/", label: "Run" },
  { prefix: "/app/vera/runs", label: "Runs" },
  { prefix: "/app/people/mosaic", label: "Mosaic" },
  { prefix: "/app/people/", label: "Profile" },
  { prefix: "/app/attendance/team", label: "Team board" },
  { prefix: "/app/leave/calendar", label: "Team calendar" },
  { prefix: "/app/payroll/runs/", label: "Run" },
  { prefix: "/app/payslips/", label: "Payslip" },
  { prefix: "/app/performance/reviews", label: "Reviews" },
  { prefix: "/app/performance/ninebox", label: "9-box" },
  // A job's tabs come before its pipeline, because their addresses start with the pipeline's.
  { prefix: "/app/recruiting/jobs/*/screening", label: "Screening" },
  { prefix: "/app/recruiting/jobs/*/rubric", label: "Rubric" },
  { prefix: "/app/recruiting/jobs/*/fairness", label: "Fairness" },
  { prefix: "/app/recruiting/jobs/", label: "Pipeline" },
  { prefix: "/app/recruiting/screenings/", label: "Scorecard" },
  { prefix: "/app/recruiting/interviews/", label: "Interview" },
  { prefix: "/app/onboarding/templates", label: "Templates" },
  { prefix: "/app/onboarding/", label: "Checklist" },
  { prefix: "/app/knowledge/", label: "Document" },
];

/**
 * `prefix` as a pattern for the start of an address. Each `*` matches one
 * part of the address (text without a slash, never empty); everything else
 * is matched as written.
 */
function prefixPattern(prefix: string): RegExp {
  const literals = prefix.split("*").map((literal) => literal.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return new RegExp(`^${literals.join("[^/]+")}`);
}

/** The labels with their prefixes turned into patterns once, rather than on every render of the topbar. */
const SUBPAGES = SUBPAGE_LABELS.map(({ prefix, label }) => ({ prefix, label, pattern: prefixPattern(prefix) }));

/** Pages reached from the account menu rather than the sidebar, with their trails. */
const ACCOUNT_PAGES: ReadonlyArray<{ href: string; trail: string[] }> = [
  { href: "/app/settings/ai-connections", trail: ["Settings", "AI connections"] },
];

/** The breadcrumb trail for the page at `pathname`, for the topbar. */
export function breadcrumbFor(pathname: string): string[] {
  const account = ACCOUNT_PAGES.find(({ href }) => pathname === href || pathname.startsWith(`${href}/`));
  if (account !== undefined) {
    return account.trail;
  }
  const section = currentLink(pathname);
  if (section === undefined) {
    return [];
  }
  const below = `${section.href}/`;
  const subpage = SUBPAGES.find(({ prefix, pattern }) => pattern.test(pathname) && prefix.startsWith(below));
  return subpage === undefined ? [section.label] : [section.label, subpage.label];
}
