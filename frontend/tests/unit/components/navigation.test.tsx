import { Suspense, type ReactNode } from "react";
import { act, render, screen, within } from "@testing-library/react";
import { ChartColumn, Target } from "lucide-react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ViewerProvider } from "@/components/session/viewer-provider";
import { BottomNav } from "@/components/shell/bottom-nav";
import {
  ADMIN_NAV,
  BOTTOM_NAV,
  HIRING_NAV,
  KNOWLEDGE_NAV,
  PAY_NAV,
  TIME_NAV,
  UPCOMING_AREAS,
  WORKSPACE_NAV,
  breadcrumbFor,
  currentLink,
  isActiveLink,
  visibleTo,
} from "@/components/shell/navigation";
import { Sidebar } from "@/components/shell/sidebar";
import { UserMenu } from "@/components/shell/user-menu";
import type { Permission, Role } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

const location = vi.hoisted(() => ({ pathname: "/app" }));

vi.mock("next/navigation", () => ({ usePathname: () => location.pathname }));

/** The permissions the API grants each role, as far as the navigation cares. */
const PERMISSIONS: Record<Role, Permission[]> = {
  employee: ["directory.read", "leave.apply"],
  manager: ["directory.read", "leave.apply", "leave.approve", "employee.private.read", "recruiting.read", "analytics.query"],
  hr: [
    "directory.read",
    "leave.approve",
    "leave.manage",
    "employee.write",
    "employee.private.read",
    "compensation.read",
    "payroll.run",
    "payroll.finalize",
    "recruiting.read",
    "analytics.query",
    "knowledge.manage",
    "audit.read",
    "ai.quality.read",
  ],
  admin: [
    "directory.read",
    "leave.approve",
    "employee.write",
    "recruiting.read",
    "analytics.query",
    "knowledge.manage",
    "audit.read",
    "admin.users",
    "admin.settings",
    "admin.jobs",
    "admin.emails",
    "ai.quality.read",
  ],
};

/** Everyone's workspace links; the roles that may question the company's data also get Analytics, last. */
const WORKSPACE_LINKS = ["Command Center", "Vera", "People", "Org chart", "Departments"];
const WORKSPACE_LINKS_WITH_ANALYTICS = [...WORKSPACE_LINKS, "Analytics"];
const TIME_LINKS = ["Attendance", "Leave", "Approvals"];
const HIRING_LINKS = ["Recruiting", "Interviews", "Onboarding"];
const KNOWLEDGE_LINKS = ["Policies", "Ask policies"];
const KNOWLEDGE_LINKS_FOR_MANAGERS = [...KNOWLEDGE_LINKS, "Search playground"];
const ADMIN_LINKS = ["Audit log", "Users and roles", "Email outbox", "Background jobs", "AI usage", "Quality"];

const DOCUMENT_ID = "0193a7c2-0000-7000-8000-000000000007";
const RUN_ID = "0193a7c2-0000-7000-8000-000000000008";
const JOB_ID = "0193a7c2-0000-7000-8000-000000000004";
const SCREENING_ID = "0193a7c2-0000-7000-8000-000000000009";

function viewer(role: Role): Viewer {
  return { userId: "user-1", email: `${role}@example.com`, role, permissions: PERMISSIONS[role], employee: null };
}

/** Renders `ui` for a viewer with `role`, and lets the viewer promise settle. */
async function renderAs(role: Role, ui: ReactNode) {
  await act(async () => {
    render(
      <ViewerProvider viewer={Promise.resolve(viewer(role))}>
        <Suspense>{ui}</Suspense>
      </ViewerProvider>,
    );
  });
}

/** The account menu, once its links (loaded after the page) are in. */
async function renderMenu(role: Role) {
  await renderAs(role, <UserMenu />);
  await screen.findByRole("button", { name: "Sign out", hidden: true });
}

function renderSidebar(role: Role) {
  return renderAs(role, <Sidebar version="0.7.0" release="Vera Copilot with Human-in-the-Loop" />);
}

/** The titles of the sidebar's link groups, top to bottom. */
function sectionTitles(nav: HTMLElement): (string | null | undefined)[] {
  return within(nav)
    .getAllByRole("list")
    .map((list) => document.getElementById(list.getAttribute("aria-labelledby") ?? "")?.textContent);
}

beforeEach(() => {
  location.pathname = "/app";
});

describe("visibleTo", () => {
  it("offers admin pages only to roles whose permissions allow them", () => {
    const labels = (role: Role) => visibleTo(viewer(role), ADMIN_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual([]);
    expect(labels("manager")).toEqual([]);
    expect(labels("hr")).toEqual(["Audit log", "AI usage", "Quality"]);
    expect(labels("admin")).toEqual(ADMIN_LINKS);
  });

  it.each(["employee", "manager", "hr", "admin"] as const)("offers a %s attendance, leave and an approvals inbox of their own", (role) => {
    expect(visibleTo(viewer(role), TIME_NAV).map((link) => link.label)).toEqual(TIME_LINKS);
  });

  it.each([
    ["employee", WORKSPACE_LINKS],
    ["manager", WORKSPACE_LINKS_WITH_ANALYTICS],
    ["hr", WORKSPACE_LINKS_WITH_ANALYTICS],
    ["admin", WORKSPACE_LINKS_WITH_ANALYTICS],
  ] as const)("offers a %s Vera, right below the Command Center, and the workspace links %j", (role, expected) => {
    expect(visibleTo(viewer(role), WORKSPACE_NAV).map((link) => link.label)).toEqual(expected);
  });

  it("links Analytics to its page with a column chart, for the holders of analytics.query only", () => {
    const analytics = WORKSPACE_NAV.find((link) => link.label === "Analytics");
    expect(analytics).toEqual({ href: "/app/analytics", label: "Analytics", icon: ChartColumn, requires: "analytics.query" });
    // Every other workspace link stays everyone's.
    expect(WORKSPACE_NAV.filter((link) => link.requires !== undefined)).toEqual([analytics]);
  });

  it("links Quality to its page with the target icon, beside AI usage, for the holders of ai.quality.read", () => {
    const quality = ADMIN_NAV.find((link) => link.label === "Quality");
    expect(quality).toEqual({ href: "/app/admin/quality", label: "Quality", icon: Target, requires: "ai.quality.read" });
    expect(ADMIN_NAV.map((link) => link.label).slice(-2)).toEqual(["AI usage", "Quality"]);
  });

  it("draws Vera with the agent mark instead of an icon, and every other link with an icon", () => {
    const vera = WORKSPACE_NAV.find((link) => link.label === "Vera");
    expect(vera).toMatchObject({ href: "/app/vera", mark: "agent" });
    expect(vera?.requires).toBeUndefined();
    const others = [...WORKSPACE_NAV, ...TIME_NAV, ...PAY_NAV, ...HIRING_NAV, ...KNOWLEDGE_NAV, ...ADMIN_NAV].filter((link) => link !== vera);
    expect(others.filter((link) => link.mark !== undefined || link.icon === undefined)).toEqual([]);
  });

  it("offers payslips to everyone, and payroll runs to the roles that run them", () => {
    const labels = (role: Role) => visibleTo(viewer(role), PAY_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual(["Payslips"]);
    expect(labels("manager")).toEqual(["Payslips"]);
    expect(labels("hr")).toEqual(["Payslips", "Payroll"]);
    expect(labels("admin")).toEqual(["Payslips"]);
  });

  it("offers interviews and onboarding to everyone, and recruiting to the roles that hire", () => {
    const labels = (role: Role) => visibleTo(viewer(role), HIRING_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual(["Interviews", "Onboarding"]);
    expect(labels("manager")).toEqual(HIRING_LINKS);
    expect(labels("hr")).toEqual(HIRING_LINKS);
    expect(labels("admin")).toEqual(HIRING_LINKS);
  });

  it("offers the policies and asking them to everyone, and the search playground to the people who manage policies", () => {
    const labels = (role: Role) => visibleTo(viewer(role), KNOWLEDGE_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual(KNOWLEDGE_LINKS);
    expect(labels("manager")).toEqual(KNOWLEDGE_LINKS);
    expect(labels("hr")).toEqual(KNOWLEDGE_LINKS_FOR_MANAGERS);
    expect(labels("admin")).toEqual(KNOWLEDGE_LINKS_FOR_MANAGERS);
  });

  it("lists nothing as arriving next: Vera, the last area, has arrived", () => {
    expect(UPCOMING_AREAS).toEqual([]);
  });

  it("keeps the same four pages on the phone's bottom bar, Vera being in the account menu and the topbar", () => {
    expect(BOTTOM_NAV.map((link) => link.label)).toEqual(["Command Center", "People", "Attendance", "Leave"]);
  });
});

describe("the sidebar", () => {
  it.each([
    ["employee", []],
    ["manager", []],
    ["hr", ["Audit log", "AI usage", "Quality"]],
    ["admin", ADMIN_LINKS],
  ] as const)("shows a %s the admin links %j", async (role, expected) => {
    await renderSidebar(role);
    const main = screen.getByRole("navigation", { name: "Main" });
    const admin = within(main).queryByRole("list", { name: "Admin" });
    const adminLabels = admin ? within(admin).getAllByRole("link").map((link) => link.textContent) : [];
    expect(adminLabels).toEqual(expected);
  });

  it.each([
    ["employee", WORKSPACE_LINKS],
    ["manager", WORKSPACE_LINKS_WITH_ANALYTICS],
    ["hr", WORKSPACE_LINKS_WITH_ANALYTICS],
    ["admin", WORKSPACE_LINKS_WITH_ANALYTICS],
  ] as const)("shows a %s the workspace links %j", async (role, expected) => {
    await renderSidebar(role);
    const workspace = within(screen.getByRole("navigation", { name: "Main" })).getByRole("list", { name: "Workspace" });
    expect(within(workspace).getAllByRole("link").map((link) => link.textContent)).toEqual(expected);
  });

  it("links Analytics to its page and draws it with an icon", async () => {
    await renderSidebar("manager");
    const analytics = within(screen.getByRole("list", { name: "Workspace" })).getByRole("link", { name: "Analytics" });
    expect(analytics.getAttribute("href")).toBe("/app/analytics");
    expect(analytics.querySelector("svg")).not.toBeNull();
  });

  it.each(["employee", "manager"] as const)("shows a %s the time and leave links, the approvals inbox included", async (role) => {
    await renderSidebar(role);
    const time = within(screen.getByRole("navigation", { name: "Main" })).getByRole("list", { name: "Time and leave" });
    expect(within(time).getAllByRole("link").map((link) => link.textContent)).toEqual(TIME_LINKS);
  });

  it("shows everyone's workspace links and the time and leave links in the first paint, before the viewer is known", async () => {
    // The viewer never arrives: only what needs no role is drawn, so Analytics waits.
    await act(async () => {
      render(
        <ViewerProvider viewer={new Promise(() => {})}>
          <Sidebar version="0.7.0" release="Vera Copilot with Human-in-the-Loop" />
        </ViewerProvider>,
      );
    });
    const main = screen.getByRole("navigation", { name: "Main" });
    expect(within(within(main).getByRole("list", { name: "Workspace" })).getAllByRole("link").map((link) => link.textContent)).toEqual(WORKSPACE_LINKS);
    expect(within(within(main).getByRole("list", { name: "Time and leave" })).getAllByRole("link").map((link) => link.textContent)).toEqual(TIME_LINKS);
  });

  it("links Vera to its page and draws it with the lapis agent mark instead of an icon", async () => {
    await renderSidebar("employee");
    const vera = within(screen.getByRole("list", { name: "Workspace" })).getByRole("link", { name: "Vera" });
    expect(vera.getAttribute("href")).toBe("/app/vera");
    expect(vera.querySelector("svg")).toBeNull();
    const mark = vera.querySelector(".bg-lapis");
    expect(mark?.getAttribute("aria-hidden")).toBe("true");
    // Every other link keeps its icon.
    const people = within(screen.getByRole("list", { name: "Workspace" })).getByRole("link", { name: "People" });
    expect(people.querySelector("svg")).not.toBeNull();
    expect(people.querySelector(".bg-lapis")).toBeNull();
  });

  it.each([
    ["employee", ["Payslips"]],
    ["hr", ["Payslips", "Payroll"]],
  ] as const)("shows a %s the pay links %j, and everyone the growth links", async (role, expected) => {
    await renderSidebar(role);
    const main = screen.getByRole("navigation", { name: "Main" });
    const pay = within(main).getByRole("list", { name: "Pay" });
    expect(within(pay).getAllByRole("link").map((link) => link.textContent)).toEqual(expected);
    const growth = within(main).getByRole("list", { name: "Growth" });
    expect(within(growth).getAllByRole("link").map((link) => link.textContent)).toEqual(["Performance", "Announcements"]);
  });

  it.each([
    ["employee", ["Interviews", "Onboarding"]],
    ["manager", HIRING_LINKS],
    ["hr", HIRING_LINKS],
  ] as const)("shows a %s the hiring links %j", async (role, expected) => {
    await renderSidebar(role);
    const hiring = within(screen.getByRole("navigation", { name: "Main" })).getByRole("list", { name: "Hiring" });
    expect(within(hiring).getAllByRole("link").map((link) => link.textContent)).toEqual(expected);
  });

  it.each([
    ["employee", KNOWLEDGE_LINKS],
    ["manager", KNOWLEDGE_LINKS],
    ["hr", KNOWLEDGE_LINKS_FOR_MANAGERS],
    ["admin", KNOWLEDGE_LINKS_FOR_MANAGERS],
  ] as const)("shows a %s the knowledge links %j", async (role, expected) => {
    await renderSidebar(role);
    const knowledge = within(screen.getByRole("navigation", { name: "Main" })).getByRole("list", { name: "Knowledge" });
    expect(within(knowledge).getAllByRole("link").map((link) => link.textContent)).toEqual(expected);
  });

  it("puts the hiring section right after growth, and knowledge right after hiring", async () => {
    await renderSidebar("admin");
    expect(sectionTitles(screen.getByRole("navigation", { name: "Main" }))).toEqual([
      "Workspace",
      "Time and leave",
      "Pay",
      "Growth",
      "Hiring",
      "Knowledge",
      "Admin",
      "System",
    ]);
  });

  it("hides the arriving next block while nothing is being built", async () => {
    await renderSidebar("hr");
    expect(screen.queryByRole("list", { name: "Arriving next" })).toBeNull();
    expect(screen.queryByText("Arriving next")).toBeNull();
    expect(screen.queryByText("Soon")).toBeNull();
  });

  it.each([
    ["/app/people/0193a7c2-0000-7000-8000-000000000001", "People"],
    ["/app/recruiting", "Recruiting"],
    ["/app/recruiting/jobs/0193a7c2-0000-7000-8000-000000000004", "Recruiting"],
    // Below both Recruiting and Interviews: only the closer one is the page.
    ["/app/recruiting/interviews", "Interviews"],
    ["/app/recruiting/interviews/0193a7c2-0000-7000-8000-000000000005", "Interviews"],
    ["/app/onboarding/templates", "Onboarding"],
    ["/app/knowledge", "Policies"],
    [`/app/knowledge/${DOCUMENT_ID}`, "Policies"],
    // Below both Policies and Ask policies (or Search playground): only the closer one is the page.
    ["/app/knowledge/ask", "Ask policies"],
    ["/app/knowledge/playground", "Search playground"],
    ["/app/admin/ai-usage", "AI usage"],
    ["/app/vera", "Vera"],
    ["/app/vera/runs", "Vera"],
    [`/app/vera/runs/${RUN_ID}`, "Vera"],
    ["/app/approvals", "Approvals"],
    ["/app/analytics", "Analytics"],
    [`/app/recruiting/jobs/${JOB_ID}/screening`, "Recruiting"],
    [`/app/recruiting/jobs/${JOB_ID}/rubric`, "Recruiting"],
    [`/app/recruiting/jobs/${JOB_ID}/fairness`, "Recruiting"],
    [`/app/recruiting/screenings/${SCREENING_ID}`, "Recruiting"],
  ])("marks the page being shown at %s, and only that one", async (pathname, expected) => {
    location.pathname = pathname;
    await renderSidebar("hr");
    const current = screen.getAllByRole("link", { current: "page" });
    expect(current.map((link) => link.textContent)).toEqual([expected]);
  });
});

describe("the account menu on phones", () => {
  it("offers everyone their AI connections before the pages", async () => {
    // The test viewer has no employee record, so there is no profile link above it.
    await renderMenu("employee");
    const labels = screen.getAllByRole("link", { hidden: true }).map((link) => link.textContent ?? "");
    expect(labels[0]).toBe("AI connections");
    expect(screen.getByRole("link", { name: "AI connections", hidden: true }).getAttribute("href")).toBe("/app/settings/ai-connections");
  });

  it.each([
    ["employee", ["Interviews", "Onboarding"]],
    ["manager", HIRING_LINKS],
  ] as const)("offers a %s the hiring pages %j", async (role, expected) => {
    await renderMenu(role);
    const labels = screen.getAllByRole("link", { hidden: true }).map((link) => link.textContent ?? "");
    expect(labels.filter((label) => HIRING_LINKS.includes(label))).toEqual(expected);
  });

  it.each([
    ["employee", KNOWLEDGE_LINKS],
    ["hr", KNOWLEDGE_LINKS_FOR_MANAGERS],
  ] as const)("offers a %s the knowledge pages %j", async (role, expected) => {
    await renderMenu(role);
    const labels = screen.getAllByRole("link", { hidden: true }).map((link) => link.textContent ?? "");
    expect(labels.filter((label) => KNOWLEDGE_LINKS_FOR_MANAGERS.includes(label))).toEqual(expected);
  });

  it("offers HR the AI usage and Quality among the admin pages", async () => {
    await renderMenu("hr");
    const labels = screen.getAllByRole("link", { hidden: true }).map((link) => link.textContent ?? "");
    expect(labels.filter((label) => ADMIN_LINKS.includes(label))).toEqual(["Audit log", "AI usage", "Quality"]);
  });

  it.each(["manager", "hr", "admin"] as const)("offers a %s the analytics page", async (role) => {
    await renderMenu(role);
    expect(screen.getByRole("link", { name: "Analytics", hidden: true }).getAttribute("href")).toBe("/app/analytics");
  });

  it("keeps the analytics page out of an employee's menu", async () => {
    await renderMenu("employee");
    expect(screen.getByRole("link", { name: "Departments", hidden: true })).toBeDefined();
    expect(screen.queryByRole("link", { name: "Analytics", hidden: true })).toBeNull();
  });

  it("offers everyone Vera, drawn with the agent mark, and the approvals inbox", async () => {
    await renderMenu("employee");
    const vera = screen.getByRole("link", { name: "Vera", hidden: true });
    expect(vera.getAttribute("href")).toBe("/app/vera");
    expect(vera.querySelector("svg")).toBeNull();
    expect(vera.querySelector(".bg-lapis")).not.toBeNull();
    expect(screen.getByRole("link", { name: "Approvals", hidden: true }).getAttribute("href")).toBe("/app/approvals");
  });
});

describe("the bottom bar on phones", () => {
  it("draws its four pages with their icons and marks the one being shown", async () => {
    location.pathname = "/app/leave/calendar";
    await act(async () => {
      render(<BottomNav />);
    });
    const links = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(["Home", "People", "Attendance", "Leave"]);
    expect(links.every((link) => link.querySelector("svg") !== null)).toBe(true);
    expect(screen.getByRole("link", { current: "page" }).textContent).toBe("Leave");
  });
});

describe("isActiveLink and breadcrumbFor", () => {
  it("treats the Command Center as exact and other sections as prefixes", () => {
    const home = { href: "/app", exact: true };
    const people = { href: "/app/people" };
    expect(isActiveLink("/app", home)).toBe(true);
    expect(isActiveLink("/app/people", home)).toBe(false);
    expect(isActiveLink("/app/people/abc", people)).toBe(true);
    expect(isActiveLink("/app/peoplex", people)).toBe(false);
  });

  it("names the section and the sub-page", () => {
    expect(breadcrumbFor("/app")).toEqual(["Command Center"]);
    expect(breadcrumbFor("/app/people")).toEqual(["People"]);
    expect(breadcrumbFor("/app/people/mosaic")).toEqual(["People", "Mosaic"]);
    expect(breadcrumbFor("/app/settings/ai-connections")).toEqual(["Settings", "AI connections"]);
    expect(breadcrumbFor("/app/people/0193a7c2-0000-7000-8000-000000000001")).toEqual(["People", "Profile"]);
    expect(breadcrumbFor("/app/admin/audit")).toEqual(["Audit log"]);
    expect(breadcrumbFor("/app/attendance/team")).toEqual(["Attendance", "Team board"]);
    expect(breadcrumbFor("/app/leave/calendar")).toEqual(["Leave", "Team calendar"]);
    expect(breadcrumbFor("/app/approvals")).toEqual(["Approvals"]);
    expect(breadcrumbFor("/app/admin/jobs")).toEqual(["Background jobs"]);
    expect(breadcrumbFor("/app/analytics")).toEqual(["Analytics"]);
  });

  it("names Vera's page, the runs list and one run", () => {
    expect(breadcrumbFor("/app/vera")).toEqual(["Vera"]);
    expect(breadcrumbFor("/app/vera/runs")).toEqual(["Vera", "Runs"]);
    expect(breadcrumbFor(`/app/vera/runs/${RUN_ID}`)).toEqual(["Vera", "Run"]);
    expect(currentLink(`/app/vera/runs/${RUN_ID}`)?.label).toBe("Vera");
    // A payroll run is still a payroll run.
    expect(breadcrumbFor("/app/payroll/runs/0193a7c2-0000-7000-8000-000000000002")).toEqual(["Payroll", "Run"]);
    expect(currentLink("/app/verae")).toBeUndefined();
  });

  it("names the pay and growth pages and their sub-pages", () => {
    expect(breadcrumbFor("/app/payroll")).toEqual(["Payroll"]);
    expect(breadcrumbFor("/app/payroll/runs/0193a7c2-0000-7000-8000-000000000002")).toEqual(["Payroll", "Run"]);
    expect(breadcrumbFor("/app/payslips")).toEqual(["Payslips"]);
    expect(breadcrumbFor("/app/payslips/0193a7c2-0000-7000-8000-000000000003")).toEqual(["Payslips", "Payslip"]);
    expect(breadcrumbFor("/app/performance")).toEqual(["Performance"]);
    expect(breadcrumbFor("/app/performance/reviews")).toEqual(["Performance", "Reviews"]);
    expect(breadcrumbFor("/app/performance/ninebox")).toEqual(["Performance", "9-box"]);
    expect(breadcrumbFor("/app/announcements")).toEqual(["Announcements"]);
  });

  it("names the knowledge pages and a document, but never calls a page with a link of its own a document", () => {
    expect(breadcrumbFor("/app/knowledge")).toEqual(["Policies"]);
    expect(breadcrumbFor(`/app/knowledge/${DOCUMENT_ID}`)).toEqual(["Policies", "Document"]);
    expect(breadcrumbFor("/app/knowledge/ask")).toEqual(["Ask policies"]);
    expect(breadcrumbFor("/app/knowledge/playground")).toEqual(["Search playground"]);
    expect(breadcrumbFor("/app/admin/ai-usage")).toEqual(["AI usage"]);
  });

  it("names nothing outside the app's sections", () => {
    expect(breadcrumbFor("/login")).toEqual([]);
    expect(breadcrumbFor("/app/knowledgebase")).toEqual([]);
  });

  it("names the hiring pages and their sub-pages", () => {
    expect(breadcrumbFor("/app/recruiting")).toEqual(["Recruiting"]);
    expect(breadcrumbFor("/app/recruiting/jobs/0193a7c2-0000-7000-8000-000000000004")).toEqual(["Recruiting", "Pipeline"]);
    expect(breadcrumbFor("/app/recruiting/interviews")).toEqual(["Interviews"]);
    expect(breadcrumbFor("/app/recruiting/interviews/0193a7c2-0000-7000-8000-000000000005")).toEqual(["Interviews", "Interview"]);
    expect(breadcrumbFor("/app/onboarding")).toEqual(["Onboarding"]);
    expect(breadcrumbFor("/app/onboarding/0193a7c2-0000-7000-8000-000000000006")).toEqual(["Onboarding", "Checklist"]);
    expect(breadcrumbFor("/app/onboarding/templates")).toEqual(["Onboarding", "Templates"]);
  });

  it("names a job's tabs and an AI scorecard", () => {
    expect(breadcrumbFor(`/app/recruiting/jobs/${JOB_ID}`)).toEqual(["Recruiting", "Pipeline"]);
    expect(breadcrumbFor(`/app/recruiting/jobs/${JOB_ID}/screening`)).toEqual(["Recruiting", "Screening"]);
    expect(breadcrumbFor(`/app/recruiting/jobs/${JOB_ID}/rubric`)).toEqual(["Recruiting", "Rubric"]);
    expect(breadcrumbFor(`/app/recruiting/jobs/${JOB_ID}/fairness`)).toEqual(["Recruiting", "Fairness"]);
    expect(breadcrumbFor(`/app/recruiting/screenings/${SCREENING_ID}`)).toEqual(["Recruiting", "Scorecard"]);
  });

  it("reads a tab only after a job's id: a missing id is no tab", () => {
    // The `*` in a tab's prefix stands for one whole, non-empty part of the address.
    expect(breadcrumbFor("/app/recruiting/jobs//screening")).toEqual(["Recruiting", "Pipeline"]);
    expect(breadcrumbFor(`/app/recruiting/jobs/${JOB_ID}/other/screening`)).toEqual(["Recruiting", "Pipeline"]);
    expect(breadcrumbFor("/app/recruiting/jobs/screening")).toEqual(["Recruiting", "Pipeline"]);
    expect(breadcrumbFor("/app/recruiting/screenings")).toEqual(["Recruiting"]);
  });

  it("finds the closest link for an address below two of them", () => {
    expect(currentLink("/app/recruiting")?.label).toBe("Recruiting");
    expect(currentLink("/app/recruiting/interviews/0193a7c2-0000-7000-8000-000000000005")?.label).toBe("Interviews");
    expect(currentLink("/app/recruitingx")).toBeUndefined();
    expect(currentLink("/login")).toBeUndefined();
    expect(currentLink("/app/knowledge/ask")?.label).toBe("Ask policies");
    expect(currentLink(`/app/knowledge/${DOCUMENT_ID}`)?.label).toBe("Policies");
    expect(currentLink("/app/analytics")?.label).toBe("Analytics");
    expect(currentLink("/app/analyticsx")).toBeUndefined();
  });
});
