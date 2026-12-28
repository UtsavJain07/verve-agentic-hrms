import { expect, test, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessible, type Persona } from "./support";

/*
 * Journey 1: signing in. Each demo person arrives on the Command Center and
 * sees the navigation their role allows; the classic form signs in with a
 * password; and a visitor without a session is sent to sign in first, then
 * on to the page they asked for.
 */

/** Attendance, leave and the approvals inbox are everyone's: what Vera proposes waits in each person's own inbox. */
const TIME_LINKS = ["Attendance", "Leave", "Approvals"];

/** Vera, the AI copilot, is a page of its own for everyone, right below the Command Center. */
const WORKSPACE_LINKS = ["Command Center", "Vera", "People", "Org chart", "Departments"];

/** Analytics is for the people who may query the organisation's data: managers, HR and admins. */
const WITH_ANALYTICS = [...WORKSPACE_LINKS, "Analytics"];

const ROLES: ReadonlyArray<{ persona: Persona; role: string; workspaceLinks: string[]; adminLinks: string[] }> = [
  { persona: "priya", role: "Employee", workspaceLinks: WORKSPACE_LINKS, adminLinks: [] },
  { persona: "arjun", role: "Manager", workspaceLinks: WITH_ANALYTICS, adminLinks: [] },
  { persona: "meera", role: "HR", workspaceLinks: WITH_ANALYTICS, adminLinks: ["Audit log", "AI usage", "Quality"] },
  { persona: "rohan", role: "HR", workspaceLinks: WITH_ANALYTICS, adminLinks: ["Audit log", "AI usage", "Quality"] },
  { persona: "kabir", role: "Admin", workspaceLinks: WITH_ANALYTICS, adminLinks: ["Audit log", "Users and roles", "Email outbox", "Background jobs", "AI usage", "Quality"] },
];

async function expectCommandCenterFor(page: Page, name: string) {
  await expect(page).toHaveURL(/\/app$/);
  await expect(page.getByRole("heading", { level: 1, name: "Your organisation at a glance" })).toBeVisible();
  await expect(page.getByText(`Welcome back, ${name.split(" ")[0]}.`)).toBeVisible();
  await expect(page.getByRole("button", { name: new RegExp(`account menu for ${name}$`) })).toBeVisible();
}

for (const { persona, role, workspaceLinks, adminLinks } of ROLES) {
  test(`${persona} (${role}) signs in from the role picker and sees the ${role} navigation`, async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByRole("heading", { level: 1, name: "Step in as anyone." })).toBeVisible();
    await expectAccessible(page);

    const name = await chooseDemoPerson(page, persona);
    await expectCommandCenterFor(page, name);

    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("list", { name: "Workspace" }).getByRole("link")).toHaveText(workspaceLinks);
    await expect(nav.getByRole("link", { name: "Vera", exact: true })).toHaveAttribute("href", "/app/vera");
    await expect(nav.getByRole("list", { name: "Time and leave" }).getByRole("link")).toHaveText(TIME_LINKS);
    // Nothing is left to arrive: the sidebar's "Arriving next" block is gone.
    await expect(page.getByRole("list", { name: "Arriving next" })).toHaveCount(0);
    if (adminLinks.length === 0) {
      await expect(nav.getByRole("list", { name: "System" })).toBeVisible();
      await expect(nav.getByRole("list", { name: "Admin" })).toHaveCount(0);
    } else {
      await expect(nav.getByRole("list", { name: "Admin" }).getByRole("link")).toHaveText(adminLinks);
    }
    // The pinned charts stream in after the rest of the Command Center, for those who may use
    // Analytics: wait for them, so the audit sees them at rest rather than mid-entrance.
    const pinned = page.getByRole("region", { name: "Pinned charts" });
    if (workspaceLinks.includes("Analytics")) {
      await expect(pinned).toBeVisible();
    } else {
      await expect(pinned).toHaveCount(0);
    }
    await expectAccessible(page);
  });
}

test("a person without the audit permission is told the audit log is not for their role", async ({ page }) => {
  await chooseDemoPerson(page, "priya");
  await page.goto("/app/admin/audit");
  await expect(page.getByRole("heading", { name: "This page is not part of your role" })).toBeVisible();
  await expectAccessible(page);
});

test("a visitor without a session signs in first, then lands where they were going", async ({ page }) => {
  await page.goto("/app/people");
  await expect(page).toHaveURL(/\/login\?next=%2Fapp%2Fpeople$/);
  await chooseDemoPerson(page, "arjun");
  await expect(page).toHaveURL(/\/app\/people$/);
  await expect(page.getByRole("heading", { level: 1, name: "Everyone at the company" })).toBeVisible();
});

test("the classic form signs in with an email and password", async ({ page }) => {
  const email = process.env.E2E_CLASSIC_EMAIL;
  const password = process.env.E2E_CLASSIC_PASSWORD;
  test.skip(
    !email || !password,
    "Set E2E_CLASSIC_EMAIL and E2E_CLASSIC_PASSWORD to an account whose password was set with `verve users set-password`.",
  );

  await page.goto("/login");
  const form = page.getByRole("region", { name: "Sign in with your email" });
  await form.getByLabel("Work email").fill(email ?? "");
  await form.getByLabel("Password").fill(password ?? "");
  await form.getByRole("button", { name: "Sign in" }).click();

  await page.waitForURL((url) => url.pathname === "/app");
  const account = page.getByRole("button", { name: /account menu for / });
  const name = /account menu for (.+)$/.exec((await account.getAttribute("aria-label")) ?? "")?.[1] ?? "";
  expect(name).not.toBe("");
  await expectCommandCenterFor(page, name);
  await expectAccessible(page);
});
