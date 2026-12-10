import { Suspense } from "react";
import { act, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ViewerProvider } from "@/components/session/viewer-provider";
import { ADMIN_NAV, breadcrumbFor, isActiveLink, visibleTo } from "@/components/shell/navigation";
import { Sidebar } from "@/components/shell/sidebar";
import type { Permission, Role } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

const location = vi.hoisted(() => ({ pathname: "/app" }));

vi.mock("next/navigation", () => ({ usePathname: () => location.pathname }));

/** The permissions the API grants each role, as far as the navigation cares. */
const PERMISSIONS: Record<Role, Permission[]> = {
  employee: ["directory.read", "leave.apply"],
  manager: ["directory.read", "leave.apply", "leave.approve", "employee.private.read"],
  hr: ["directory.read", "employee.write", "employee.private.read", "compensation.read", "audit.read"],
  admin: ["directory.read", "employee.write", "audit.read", "admin.users", "admin.settings"],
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
          <Sidebar version="0.2.0" release="Identity and Org" />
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
    expect(labels("admin")).toEqual(["Audit log", "Users and roles"]);
  });
});

describe("the sidebar", () => {
  it.each([
    ["employee", []],
    ["manager", []],
    ["hr", ["Audit log"]],
    ["admin", ["Audit log", "Users and roles"]],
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
  });
});
