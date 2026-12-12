import { Suspense } from "react";
import { act, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ViewerProvider } from "@/components/session/viewer-provider";
import { ADMIN_NAV, BOTTOM_NAV, PAY_NAV, TIME_NAV, UPCOMING_AREAS, breadcrumbFor, isActiveLink, visibleTo } from "@/components/shell/navigation";
import { Sidebar } from "@/components/shell/sidebar";
import type { Permission, Role } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

const location = vi.hoisted(() => ({ pathname: "/app" }));

vi.mock("next/navigation", () => ({ usePathname: () => location.pathname }));

/** The permissions the API grants each role, as far as the navigation cares. */
const PERMISSIONS: Record<Role, Permission[]> = {
  employee: ["directory.read", "leave.apply"],
  manager: ["directory.read", "leave.apply", "leave.approve", "employee.private.read"],
  hr: [
    "directory.read",
    "leave.approve",
    "leave.manage",
    "employee.write",
    "employee.private.read",
    "compensation.read",
    "payroll.run",
    "payroll.finalize",
    "audit.read",
  ],
  admin: ["directory.read", "leave.approve", "employee.write", "audit.read", "admin.users", "admin.settings", "admin.jobs", "admin.emails"],
};

function viewer(role: Role): Viewer {
  return { userId: "user-1", email: `${role}@example.com`, role, permissions: PERMISSIONS[role], employee: null };
}

/** Renders the sidebar for a viewer with `role`, and lets the viewer promise settle. */
async function renderSidebar(role: Role) {
  await act(async () => {
    render(
      <ViewerProvider viewer={Promise.resolve(viewer(role))}>
        <Suspense>
          <Sidebar version="0.4.0" release="Payroll, Performance and Announcements" />
        </Suspense>
      </ViewerProvider>,
    );
  });
}

beforeEach(() => {
  location.pathname = "/app";
});

describe("visibleTo", () => {
  it("offers admin pages only to roles whose permissions allow them", () => {
    const labels = (role: Role) => visibleTo(viewer(role), ADMIN_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual([]);
    expect(labels("manager")).toEqual([]);
    expect(labels("hr")).toEqual(["Audit log"]);
    expect(labels("admin")).toEqual(["Audit log", "Users and roles", "Email outbox", "Background jobs"]);
  });

  it("offers attendance and leave to everyone, and the approvals inbox to the roles that decide", () => {
    const labels = (role: Role) => visibleTo(viewer(role), TIME_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual(["Attendance", "Leave"]);
    expect(labels("manager")).toEqual(["Attendance", "Leave", "Approvals"]);
    expect(labels("hr")).toEqual(["Attendance", "Leave", "Approvals"]);
    expect(labels("admin")).toEqual(["Attendance", "Leave", "Approvals"]);
  });

  it("offers payslips to everyone, and payroll runs to the roles that run them", () => {
    const labels = (role: Role) => visibleTo(viewer(role), PAY_NAV).map((link) => link.label);
    expect(labels("employee")).toEqual(["Payslips"]);
    expect(labels("manager")).toEqual(["Payslips"]);
    expect(labels("hr")).toEqual(["Payslips", "Payroll"]);
    expect(labels("admin")).toEqual(["Payslips"]);
  });

  it("no longer lists payroll as arriving next", () => {
    expect(UPCOMING_AREAS.map((area) => area.label)).toEqual(["Recruiting", "Vera"]);
  });

  it("keeps the same four pages on the phone's bottom bar", () => {
    expect(BOTTOM_NAV.map((link) => link.label)).toEqual(["Command Center", "People", "Attendance", "Leave"]);
  });
});

describe("the sidebar", () => {
  it.each([
    ["employee", []],
    ["manager", []],
    ["hr", ["Audit log"]],
    ["admin", ["Audit log", "Users and roles", "Email outbox", "Background jobs"]],
  ] as const)("shows a %s the admin links %j", async (role, expected) => {
    await renderSidebar(role);
    const main = screen.getByRole("navigation", { name: "Main" });
    // The workspace links are the same for everyone.
    const workspace = within(main).getByRole("list", { name: "Workspace" });
    expect(within(workspace).getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Command Center",
      "People",
      "Org chart",
      "Departments",
    ]);
    const admin = within(main).queryByRole("list", { name: "Admin" });
    const adminLabels = admin ? within(admin).getAllByRole("link").map((link) => link.textContent) : [];
    expect(adminLabels).toEqual(expected);
  });

  it.each([
    ["employee", ["Attendance", "Leave"]],
    ["manager", ["Attendance", "Leave", "Approvals"]],
  ] as const)("shows a %s the time and leave links %j", async (role, expected) => {
    await renderSidebar(role);
    const time = within(screen.getByRole("navigation", { name: "Main" })).getByRole("list", { name: "Time and leave" });
    expect(within(time).getAllByRole("link").map((link) => link.textContent)).toEqual(expected);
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

  it("lists only what is still being built as arriving next, as text", async () => {
    await renderSidebar("hr");
    const upcoming = screen.getByRole("list", { name: "Arriving next" });
    expect(within(upcoming).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["RecruitingSoon", "VeraSoon"]);
    expect(within(upcoming).queryAllByRole("link")).toEqual([]);
  });

  it("marks the page being shown, and only that one", async () => {
    location.pathname = "/app/people/0193a7c2-0000-7000-8000-000000000001";
    await renderSidebar("hr");
    const current = screen.getAllByRole("link", { current: "page" });
    expect(current.map((link) => link.textContent)).toEqual(["People"]);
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
    expect(breadcrumbFor("/app/people/0193a7c2-0000-7000-8000-000000000001")).toEqual(["People", "Profile"]);
    expect(breadcrumbFor("/app/admin/audit")).toEqual(["Audit log"]);
    expect(breadcrumbFor("/app/attendance/team")).toEqual(["Attendance", "Team board"]);
    expect(breadcrumbFor("/app/leave/calendar")).toEqual(["Leave", "Team calendar"]);
    expect(breadcrumbFor("/app/approvals")).toEqual(["Approvals"]);
    expect(breadcrumbFor("/app/admin/jobs")).toEqual(["Background jobs"]);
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
});
