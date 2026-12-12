import { expect, test } from "@playwright/test";

import { chooseDemoPerson, expectAccessible } from "./support";

/*
 * Journey 2: Meera from HR adds a new employee under Arjun, finds them in
 * the directory, and sees them on the org chart under Arjun. The new person
 * gets a unique name on every run, because the demo data is shared and
 * people are never deleted.
 */

const MANAGER = "Arjun Mehta";

/** Letters only, so the name reads like a name and searches cleanly: "qxbkfzab". */
function uniqueSuffix(): string {
  return Date.now()
    .toString(36)
    .replace(/\d/g, (digit) => "abcdefghij"[Number(digit)] ?? "z");
}

test("HR adds an employee, finds them in the directory and on the org chart under their manager", async ({ page }) => {
  const lastName = `Test${uniqueSuffix()}`;
  const fullName = `Ishita ${lastName}`;
  const email = `ishita.${lastName.toLowerCase()}@example.com`;

  await chooseDemoPerson(page, "meera");
  await page.goto("/app/people");
  await expect(page.getByRole("heading", { level: 1, name: "Everyone at the company" })).toBeVisible();
  await expectAccessible(page);

  // The form.
  await page.getByRole("button", { name: "Add employee" }).click();
  const dialog = page.getByRole("dialog", { name: "Add employee" });
  await expect(dialog).toBeVisible();
  await expectAccessible(page);

  await dialog.getByLabel("First name", { exact: true }).fill("Ishita");
  await dialog.getByLabel("Last name", { exact: true }).fill(lastName);
  await dialog.getByRole("textbox", { name: "Work email" }).fill(email);
  await dialog.getByLabel("Job title", { exact: true }).fill("Data Analyst");
  await dialog.getByLabel("Grade", { exact: true }).selectOption("L3");
  await dialog.getByLabel("Department", { exact: true }).selectOption({ label: "Engineering" });
  await dialog.getByLabel("Office", { exact: true }).selectOption({ index: 1 });
  await dialog.getByRole("combobox", { name: "Manager (optional)" }).fill("Arjun");
  await dialog.getByRole("option", { name: new RegExp(MANAGER) }).click();
  await expect(dialog.getByRole("button", { name: `Remove ${MANAGER} as manager` })).toBeVisible();
  await dialog.getByRole("button", { name: "Add employee" }).click();

  // The welcome.
  await expect(page.getByRole("dialog").getByRole("heading", { name: "Ishita is on the team" })).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // The directory finds them.
  await page.getByRole("searchbox", { name: "Search people" }).fill(lastName);
  const link = page.getByRole("link", { name: fullName });
  await expect(link).toBeVisible();
  await expectAccessible(page);
  const newId = /\/app\/people\/([0-9a-f-]{36})$/.exec((await link.getAttribute("href")) ?? "")?.[1];
  expect(newId).toBeTruthy();

  // The org chart shows them under Arjun: their card, and the line from Arjun's card to theirs.
  const managers = await (await page.request.get(`/api/proxy/people?q=${encodeURIComponent(MANAGER)}&limit=5`)).json();
  const managerId: string | undefined = managers.items.find((person: { name: string }) => person.name === MANAGER)?.id;
  expect(managerId).toBeTruthy();

  // axe measures what is on screen, so the chart should be still when it looks: with reduced
  // motion it lands on the new card at once, without the glide or the cards rising in.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`/app/org?focus=${newId}`);
  const chart = page.getByTestId("org-chart");
  await expect(chart).toHaveAttribute("data-render-ms", /^\d+$/);
  await expect(page.getByTestId(`rf__node-${newId}`)).toContainText(fullName);
  await expect(page.getByTestId(`rf__edge-e-${managerId}-${newId}`)).toBeAttached();

  // The whole company (about 150 people) is drawn in under a second, from data to painted cards.
  const cards = Number(await chart.getAttribute("data-node-count"));
  const renderMs = Number(await chart.getAttribute("data-render-ms"));
  test.info().annotations.push({ type: "org chart", description: `${cards} cards drawn in ${renderMs} ms` });
  expect(cards).toBeGreaterThanOrEqual(145);
  expect(renderMs).toBeLessThan(1_000);
  await expectAccessible(page);
});
