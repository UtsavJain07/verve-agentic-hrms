import { expect, test, type Page } from "@playwright/test";

import { AFTER_THE_PAYROLL_RULES, chooseDemoPerson, expectAccessibleInBothThemes, newContextAt } from "./support";

/*
 * Journey 4: a month's payroll, from a new run to Priya's payslip.
 *
 * The month is today's, read from the API, whose clock stands at the anchor
 * date on the stack the journeys run on. Every browser's own clock reads
 * 1 June 2027, past the last payroll rules file, so the journey also shows
 * that no page takes the month from the browser.
 *
 * Meera starts the run and computes it, and the page follows the compute to
 * Computed without a reload. The run shows where the money goes; the seeded
 * person without a bank account is flagged, which holds back submitting
 * until Meera accepts it with a note (and the rest with one note). Meera
 * submits, and is told another HR user must finalize. Kabir, an admin, sees
 * no payroll at all. Rohan, waiting on the approvals inbox in a second
 * browser, sees the run arrive, finalizes it from the card with the stamp.
 * Priya then finds the new payslip, and its printout leaves the app around
 * it out.
 *
 * A final run cannot change, so the journey runs once per database: when
 * this month's run is already final it stops at once and asks for a reseed.
 * A run left halfway by an earlier attempt is picked up where it stands.
 */

interface Run {
  id: string;
  period: string;
  status: "draft" | "computing" | "computed" | "in_review" | "finalized" | "paid";
  version: number;
}

interface Anomaly {
  id: string;
  rule: string;
  status: "open" | "accepted" | "fixed";
  employee: { name: string };
}

const MONTH = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });

/** "December 2026", as the app names a month. */
const monthLabel = (period: string) => MONTH.format(Date.parse(`${period}-01T00:00:00Z`));

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** Changes carry the CSRF header and the page's origin, as the app's own requests do. */
async function apiPost<T>(page: Page, path: string, data?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const response = await page.request.post(`/api/proxy${path}`, {
    data,
    headers: { "x-verve-csrf": "1", origin: new URL(page.url()).origin, ...headers },
  });
  expect(response.ok(), `POST ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

async function runFor(page: Page, period: string): Promise<Run | undefined> {
  const { items } = await apiGet<{ items: Run[] }>(page, "/payroll/runs?limit=24");
  return items.find((run) => run.period === period);
}

/**
 * Notes, from now on, whether the run page shows the computing step and its
 * progress, however briefly: a small company computes in about a second.
 */
async function watchTheCompute(page: Page) {
  await page.evaluate(() => {
    const seen = { computing: false, progress: "" };
    Object.assign(window, { computeSeen: seen });
    const look = () => {
      if (document.querySelector('[data-testid="run-header"][data-status="computing"] [data-step="computing"][aria-current="step"]')) {
        seen.computing = true;
      }
      const progress = document.querySelector('[data-testid="run-header"] [data-testid="stepper-progress"]')?.textContent;
      if (progress) {
        seen.progress = progress;
      }
    };
    new MutationObserver(look).observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true });
    look();
  });
}

async function whatTheComputeShowed(page: Page): Promise<{ computing: boolean; progress: string }> {
  return page.evaluate(() => (window as unknown as { computeSeen: { computing: boolean; progress: string } }).computeSeen);
}

test("Meera runs this month's payroll, Rohan finalizes it from the inbox, and Priya reads the payslip", async ({ browser }) => {
  test.setTimeout(300_000);
  const meeraContext = await newContextAt(browser, AFTER_THE_PAYROLL_RULES);
  const rohanContext = await newContextAt(browser, AFTER_THE_PAYROLL_RULES);
  const kabirContext = await newContextAt(browser, AFTER_THE_PAYROLL_RULES);
  const priyaContext = await newContextAt(browser, AFTER_THE_PAYROLL_RULES);
  const meera = await meeraContext.newPage();
  const rohan = await rohanContext.newPage();
  const kabir = await kabirContext.newPage();
  const priya = await priyaContext.newPage();

  try {
    // The month is today's, by the API's clock. A run already final means this database has had its turn.
    await chooseDemoPerson(meera, "meera");
    const { clock } = await apiGet<{ clock: { today: string } }>(meera, "/meta");
    const period = clock.today.slice(0, 7);
    const label = monthLabel(period);
    test.info().annotations.push({ type: "month", description: label });
    let existing = await runFor(meera, period);
    if (existing?.status === "finalized" || existing?.status === "paid") {
      throw new Error("J4 needs a fresh database: run `make seed`, or on a replayed stack `make destroy` and `make up-replay`");
    }
    if (existing?.status === "computing") {
      await expect.poll(async () => (await runFor(meera, period))?.status, { timeout: 90_000 }).not.toBe("computing");
      existing = await runFor(meera, period);
    }
    if (existing?.status === "in_review") {
      const note = { note: "Picked up again by the end-to-end journey." };
      await apiPost(meera, `/payroll/runs/${existing.id}/reopen`, note, { "If-Match": `"${existing.version}"` });
    }

    // Rohan waits on the approvals inbox, its live connection up, before anything is submitted.
    await chooseDemoPerson(rohan, "rohan");
    await rohan.goto("/app/approvals");
    await expect(rohan.getByRole("heading", { level: 1, name: "Approvals" })).toBeVisible();
    await expect(rohan.getByTestId("inbox-count")).toHaveAttribute("data-count", /^\d+$/);
    await expect(rohan.getByTestId("notification-bell")).toHaveAttribute("data-stream", "open", { timeout: 15_000 });
    await expectAccessibleInBothThemes(rohan);

    // Meera opens Payroll from the navigation.
    await meera.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Payroll", exact: true }).click();
    await expect(meera).toHaveURL(/\/app\/payroll$/);
    await expect(meera.getByRole("heading", { level: 1, name: "Payroll" })).toBeVisible();
    await expect(meera.getByTestId("run-count")).toBeVisible();
    await expectAccessibleInBothThemes(meera);

    if (existing) {
      await meera.locator(`[data-testid="run-card"][data-period="${period}"]`).getByRole("link", { name: label }).click();
    } else {
      // A new run for this month.
      await meera.getByRole("button", { name: "New run" }).click();
      const dialog = meera.getByRole("dialog", { name: "New run" });
      const month = dialog.locator(`[data-testid="run-month"][data-period="${period}"]`);
      await expect(month.getByRole("radio")).toBeEnabled();
      await month.getByRole("radio").check();
      await expectAccessibleInBothThemes(meera);
      await dialog.getByRole("button", { name: `Start the ${label} run` }).click();
    }
    await meera.waitForURL(/\/app\/payroll\/runs\/[^/]+$/);
    const runId = new URL(meera.url()).pathname.split("/").at(-1) as string;
    const header = meera.getByTestId("run-header");
    await expect(header.getByTestId("run-period")).toHaveText(label);
    await expect(header).toHaveAttribute("data-status", /^(draft|computed)$/);
    await expectAccessibleInBothThemes(meera);

    // Compute (or recompute what an earlier attempt computed): the page follows it to Computed by itself.
    const actions = meera.getByTestId("run-actions");
    await watchTheCompute(meera);
    if ((await header.getAttribute("data-status")) === "draft") {
      await actions.getByRole("button", { name: "Compute", exact: true }).click();
    } else {
      await actions.getByRole("button", { name: "Recompute" }).click();
      await meera.getByRole("alertdialog", { name: `Recompute ${label}?` }).getByRole("button", { name: "Recompute" }).click();
    }
    await expect(header).toHaveAttribute("data-status", "computed", { timeout: 90_000 });
    await expect(header.locator('[aria-current="step"]')).toHaveAttribute("data-step", "computed");
    const shown = await whatTheComputeShowed(meera);
    expect(shown.computing, "the stepper showed the computing step while the run computed").toBe(true);
    if (shown.progress) {
      expect(shown.progress).toMatch(/^[\d,]+ of [\d,]+ (person|people)$/);
    }
    test.info().annotations.push({ type: "progress", description: shown.progress || "the compute finished before a progress report" });

    // Where the money goes: from cost to company to take-home pay, and by department.
    const results = meera.getByTestId("run-results");
    await expect(results.getByTestId("pay-sankey")).toBeVisible();
    await expect(results.getByTestId("department-bars")).toBeVisible();
    await expectAccessibleInBothThemes(meera);

    // The seeded person without a bank account is flagged.
    const anomalies = await apiGet<Anomaly[]>(meera, `/payroll/runs/${runId}/anomalies`);
    const missingBank = anomalies.find((anomaly) => anomaly.rule === "missing_bank");
    expect(missingBank, "the seeded person without a bank account is flagged").toBeTruthy();
    const flagged = (missingBank as Anomaly).employee.name;
    const panel = meera.getByTestId("anomalies-panel");
    const bankRow = panel.locator('[data-testid="anomaly"][data-rule="missing_bank"]').filter({ hasText: flagged });
    const submit = actions.getByRole("button", { name: "Submit for review" });

    if ((missingBank as Anomaly).status === "open") {
      await expect(bankRow).toContainText("Missing bank details");
      // Submitting waits for the high anomaly, and says why.
      await expect(submit).toHaveAttribute("aria-disabled", "true");
      await expect(meera.getByTestId("submit-blocked")).toContainText("still open");

      await bankRow.getByRole("button", { name: `Accept missing bank details for ${flagged}` }).click();
      const why = "A new bank account is waiting for HR's approval; the pay goes out once it is in.";
      await bankRow.getByLabel(`Why this is fine for ${flagged.split(" ")[0]}`).fill(why);
      await expectAccessibleInBothThemes(meera);
      await bankRow.getByRole("button", { name: "Accept with this note" }).click();
      await expect(bankRow).toHaveCount(0);
    }

    // The rest, with one note.
    const stillOpen = await apiGet<Anomaly[]>(meera, `/payroll/runs/${runId}/anomalies?status=open`);
    if (stillOpen.length > 0) {
      await panel.getByRole("button", { name: "Accept the rest" }).click();
      await panel.getByLabel(/^One note for all/).fill("Checked each one with the team leads this month.");
      await panel.getByRole("button", { name: `Accept ${stillOpen.length} with this note` }).click();
    }
    await expect(panel.getByTestId("anomaly-summary")).toHaveText(/^Nothing open\./);

    // Meera submits it for review.
    await expect(submit).not.toHaveAttribute("aria-disabled", "true");
    await submit.click();
    const submitDialog = meera.getByRole("dialog", { name: `Submit ${label} for review` });
    await submitDialog.getByLabel("Note for the finalizer (optional)").fill("Every anomaly checked; the bank form is on paper.");
    await expectAccessibleInBothThemes(meera);
    await submitDialog.getByRole("button", { name: "Submit for review" }).click();
    await expect(header).toHaveAttribute("data-status", "in_review");

    // Finalizing is for someone else: Meera computed and submitted the run.
    await actions.getByRole("button", { name: "Finalize" }).click();
    const explained = meera.getByTestId("finalize-dialog");
    await expect(explained.getByTestId("four-eyes")).toContainText("another HR user must finalize it");
    await expect(explained.getByRole("button", { name: `Finalize ${label}` })).toHaveCount(0);
    await expectAccessibleInBothThemes(meera);
    await explained.getByRole("button", { name: "Close" }).last().click();
    await expect(explained).toBeHidden();

    // Kabir, an admin, has no payroll: no link, a refusal at the address, and no card in the inbox.
    await chooseDemoPerson(kabir, "kabir");
    await expect(kabir.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Payroll", exact: true })).toHaveCount(0);
    await kabir.goto("/app/payroll");
    await expect(kabir.getByRole("heading", { name: "This page is not part of your role" })).toBeVisible();
    await expectAccessibleInBothThemes(kabir);
    await kabir.goto("/app/approvals");
    await expect(kabir.getByTestId("inbox-count")).toHaveAttribute("data-count", /^\d+$/);
    await expect(kabir.getByTestId("inbox-item").filter({ hasText: `Payroll for ${label}` })).toHaveCount(0);
    await expect(kabir.getByTestId("payroll-run-brief")).toHaveCount(0);
    await expectAccessibleInBothThemes(kabir);

    // Rohan's inbox, open all along, shows the run without a reload.
    const subject = `Payroll for ${label}`;
    const queued = rohan.getByTestId("inbox-item").filter({ hasText: subject });
    await expect(queued).toBeVisible({ timeout: 30_000 });
    await queued.getByRole("button").click();
    const card = rohan.getByTestId("approval-card").filter({ hasText: subject });
    await expect(card.getByTestId("approval-subject")).toHaveText(subject);
    await expect(card.getByTestId("payroll-run-brief")).toBeVisible();
    await expect(card.getByTestId("run-totals")).toBeVisible();
    await expectAccessibleInBothThemes(rohan);

    // A opens the finalize dialog; the month is typed, then the stamp lands.
    await rohan.keyboard.press("a");
    const finalize = rohan.getByTestId("finalize-dialog");
    await expect(finalize.getByTestId("four-eyes")).toContainText("You did neither, so you can.");
    await finalize.getByLabel(`Type ${label} to confirm`).fill(label);
    await expectAccessibleInBothThemes(rohan);
    await finalize.getByRole("button", { name: `Finalize ${label}` }).click();
    await expect(finalize.getByTestId("stamp")).toHaveAttribute("data-decision", "finalize");
    await expect(finalize).toBeHidden();
    await expect(queued).toHaveCount(0);

    // The run is final, on Rohan's page and, live, on Meera's.
    await expect(header).toHaveAttribute("data-status", "finalized", { timeout: 30_000 });
    await rohan.goto(`/app/payroll/runs/${runId}`);
    await expect(rohan.getByTestId("run-header")).toHaveAttribute("data-status", "finalized");
    await expect(rohan.getByTestId("run-header").getByTestId("run-status")).toHaveText("Finalized");
    await expectAccessibleInBothThemes(rohan);

    // Priya finds the new month among the payslips and opens it.
    await chooseDemoPerson(priya, "priya");
    await priya.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Payslips", exact: true }).click();
    await expect(priya.getByRole("heading", { level: 1, name: "Payslips" })).toBeVisible();
    const latest = priya.getByTestId("latest-payslip");
    await expect(latest.getByRole("heading", { name: label })).toBeVisible();
    await expect(priya.locator(`[data-testid="payslip-card"][data-period="${period}"]`)).toBeVisible();
    await expect(priya.getByRole("link", { name: "your bank details" })).toHaveAttribute("href", /^\/app\/people\/[^/?]+\?tab=private$/);
    await expectAccessibleInBothThemes(priya);

    await latest.getByRole("link", { name: "Open payslip" }).click();
    await priya.waitForURL(/\/app\/payslips\/[^/?]+$/);
    const payslip = priya.getByTestId("payslip");
    await expect(payslip.getByTestId("pay-donut")).toBeVisible();
    await expect(payslip.getByRole("table", { name: "Earnings" })).toBeVisible();
    await expect(payslip.getByRole("table", { name: "Deductions" })).toBeVisible();
    await expect(priya.getByTestId("payslip-draft")).toHaveCount(0);
    await expectAccessibleInBothThemes(priya);

    // Printed, the payslip stands alone: no navigation and no way back, the footer kept.
    const back = priya.getByRole("link", { name: "Your payslips", exact: true });
    await expect(back).toBeVisible();
    await priya.emulateMedia({ media: "print" });
    await expect(priya.getByRole("navigation", { name: "Main" })).toBeHidden();
    await expect(back).toBeHidden();
    await expect(payslip).toBeVisible();
    await expect(payslip.getByTestId("payslip-footer")).toBeVisible();
    await priya.emulateMedia({ media: null });
  } finally {
    await meeraContext.close();
    await rohanContext.close();
    await kabirContext.close();
    await priyaContext.close();
  }
});
