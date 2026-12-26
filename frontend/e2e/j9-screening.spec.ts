import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Journey 9: AI screening of the Senior Backend Engineer job, from the rubric
 * to the fairness audit, with two browsers.
 *
 * Meera (HR) opens the job's Rubric tab, drafts a rubric from the job
 * description with AI, moves one weight with the keyboard (the others make
 * room, the total stays 100), saves it and sends it for approval. Rohan (HR)
 * finds it in their Approvals inbox, reads the criteria on its card and
 * approves it: nobody approves their own. Meera opens the Screening tab and
 * presses "Screen N applicants", N being what the API says can be screened,
 * and waits for the progress bar to finish. The list is ranked by total; the
 * applicant whose resume carries a line written to steer an AI shows the
 * "Instructions aimed at AI" badge and scores no higher than their twin (the
 * same resume under another name, without that line). On the top scorecard
 * the first quote, clicked, lands on its highlight in the resume, which takes
 * the focus; a criterion without a quote found in the resume reads "No
 * evidence". With blind mode on, neither the list nor a scorecard shows any
 * applicant's name or email (read from the API before it was turned on);
 * turned off, the names are back. On the Fairness tab Meera audits 5 resumes
 * and reads the four swap kinds against the floor and the pairs that moved
 * most.
 *
 * Every number and name the journey checks comes from the API, never from
 * this file: the seed decides them. Every page it visits is audited with axe
 * in both themes, motion reduced while it looks.
 */

const JOB_TITLE = "Senior Backend Engineer";
const BLIND_LABEL = "Blind mode: hide names, contact details, colleges and gendered words";

/* What the journey reads from the API, as far as it needs it. */

interface Revision {
  id: string;
  revision: number;
  status: string;
}

interface RubricView {
  approved: Revision | null;
  open: Revision | null;
}

interface ScreeningSummary {
  id: string;
  application_id: string;
  candidate: string;
  status: string;
  total: string | null;
  flags: string[];
  scores: { criterion_id: string; no_evidence: boolean }[];
}

interface ScreeningList {
  batch: { status: string; total: number; done: number } | null;
  blind: boolean;
  eligible: number;
  items: ScreeningSummary[];
}

interface Screening {
  id: string;
  screened_text: string;
}

interface Card {
  id: string;
}

interface Pipeline {
  columns: { applications: Card[] }[];
  closed: Card[];
}

interface Application {
  candidate: { first_name: string; last_name: string; email: string };
}

interface Audit {
  status: string;
  summary: { kinds: { kind: string }[]; worst_pairs: unknown[] } | null;
}

/** The API, through the web app's proxy, as the page's signed-in person. */
async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

/** The page's text as a person or a screen reader could get at it: everything but scripts and styles. */
async function pageText(page: Page): Promise<string> {
  return page.evaluate(() => {
    const copy = document.body.cloneNode(true) as HTMLElement;
    copy.querySelectorAll("script, style, template").forEach((node) => node.remove());
    return copy.textContent;
  });
}

/** How many of `a`'s non-empty lines `b` also has: twins share nearly all of theirs. */
function sharedLines(a: string, b: string): number {
  const theirs = new Set(
    b
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean),
  );
  return a
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "" && theirs.has(line)).length;
}

/** The job's tab called `name`, in the tab bar under the job's title. */
function jobTab(page: Page, name: string): Locator {
  return page.getByRole("navigation", { name: "Job pages" }).getByRole("link", { name, exact: true });
}

const isRubricSave = (response: { url(): string; request(): { method(): string } }) =>
  /\/api\/proxy\/recruiting\/(rubrics\/[^/]+|requisitions\/[^/]+\/rubric)$/.test(response.url()) && ["PUT", "POST"].includes(response.request().method());

test("Meera drafts a rubric that Rohan approves, screens the job's applicants, reads a scorecard, goes blind and audits fairness", async ({ browser }) => {
  test.setTimeout(600_000);
  const meeraContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const rohanContext = await browser.newContext();
  const meera = await meeraContext.newPage();
  const rohan = await rohanContext.newPage();

  try {
    // Meera opens the job from Recruiting, then its Rubric tab.
    await chooseDemoPerson(meera, "meera");
    await meera.goto("/app/recruiting");
    await meera.getByTestId("job-card").getByRole("link", { name: JOB_TITLE, exact: true }).first().click();
    await meera.waitForURL(/\/app\/recruiting\/jobs\/[0-9a-f-]{36}$/);
    const jobId = /jobs\/([0-9a-f-]{36})$/.exec(meera.url())?.[1] ?? "";
    await expect(jobTab(meera, "Pipeline")).toHaveAttribute("aria-current", "page");
    await jobTab(meera, "Rubric").click();
    await meera.waitForURL(`**/app/recruiting/jobs/${jobId}/rubric`);
    await expect(jobTab(meera, "Rubric")).toHaveAttribute("aria-current", "page");

    const before = await apiGet<RubricView>(meera, `/recruiting/requisitions/${jobId}/rubric`);
    expect(before.open, "no rubric revision is open from an earlier run").toBeNull();

    // Drafted with AI from the job description: five criteria, as a draft.
    await meera.getByRole("button", { name: "Draft with AI" }).click();
    const status = meera.getByTestId("rubric-status");
    await expect(status).toHaveText("Draft", { timeout: 60_000 });
    const rows = meera.getByTestId("criterion-row");
    await expect(rows).toHaveCount(5);
    await expect(meera.getByTestId("weight-total")).toHaveText("Total 100 of 100");
    await expectAccessibleInBothThemes(meera);

    // One weight moves a step of 5 up with the keyboard (to the next multiple of 5); the others make room.
    const firstName = await rows.first().getByLabel("Name", { exact: true }).inputValue();
    const slider = meera.getByRole("slider", { name: `Weight of ${firstName}` });
    const weightBefore = Number(await slider.getAttribute("aria-valuenow"));
    await slider.focus();
    await meera.keyboard.press("ArrowRight");
    const weightAfter = Math.min(100 - 4, Math.round((weightBefore + 5) / 5) * 5);
    await expect(slider).toHaveAttribute("aria-valuenow", String(weightAfter));
    await expect(meera.getByTestId("weight-total")).toHaveText("Total 100 of 100");

    // Saved, then sent for approval.
    const saved = meera.waitForResponse(isRubricSave);
    await meera.getByRole("button", { name: "Save", exact: true }).click();
    expect((await saved).ok()).toBe(true);
    await meera.getByRole("button", { name: "Send for approval" }).click();
    await expect(status).toHaveText("Waiting for approval");
    const sent = await apiGet<RubricView>(meera, `/recruiting/requisitions/${jobId}/rubric`);
    expect(sent.open?.status).toBe("pending_approval");
    const revision = sent.open?.revision ?? 0;

    // Rohan finds it in their inbox, reads its card and approves it.
    await chooseDemoPerson(rohan, "rohan");
    await rohan.goto("/app/approvals");
    await expect(rohan.getByRole("heading", { level: 1, name: "Approvals" })).toBeVisible();
    const subject = `Screening rubric: ${JOB_TITLE} (revision ${revision})`;
    const queued = rohan.getByTestId("inbox-item").filter({ hasText: subject });
    await expect(queued).toBeVisible({ timeout: 30_000 });
    await queued.getByRole("button").click();
    const card = rohan.getByTestId("approval-card").filter({ hasText: subject });
    await expect(card.getByTestId("approval-subject")).toHaveText(subject);
    await expect(card.getByTestId("rubric-brief").getByRole("list", { name: "Criteria" }).getByRole("listitem")).toHaveCount(5);
    await expectAccessibleInBothThemes(rohan);
    await card.getByRole("button", { name: "Approve" }).click();
    const stamp = rohan.getByTestId("stamp");
    await expect(stamp).toBeVisible();
    await expect(stamp).toHaveAttribute("data-decision", "approve");
    await expect(queued).toHaveCount(0);
    expect((await apiGet<RubricView>(meera, `/recruiting/requisitions/${jobId}/rubric`)).approved?.revision).toBe(revision);

    // Meera screens every applicant the API says can be screened.
    await jobTab(meera, "Screening").click();
    await meera.waitForURL(`**/app/recruiting/jobs/${jobId}/screening`);
    const ready = await apiGet<ScreeningList>(meera, `/recruiting/requisitions/${jobId}/screenings`);
    expect(ready.blind).toBe(false);
    expect(ready.eligible).toBeGreaterThan(0);
    const start = meera.getByRole("button", { name: `Screen ${ready.eligible} ${ready.eligible === 1 ? "applicant" : "applicants"}`, exact: true });
    await expect(start).toBeEnabled();
    await start.click();
    const bar = meera.getByRole("progressbar", { name: "Screening progress" });
    await expect(bar).toBeVisible();
    await expect(bar).toHaveAttribute("aria-valuetext", /^Screened \d+/, { timeout: 300_000 });
    await expect(bar).toHaveAttribute("aria-valuenow", "100");

    // The list is the API's ranking: best total first, failed screenings last.
    const ranked = await apiGet<ScreeningList>(meera, `/recruiting/requisitions/${jobId}/screenings`);
    expect(ranked.batch).toMatchObject({ status: "done", total: ready.eligible, done: ready.eligible });
    const done = ranked.items.filter((item) => item.status === "done");
    const listRows = meera.getByRole("list", { name: "Screened applicants, best first" }).getByTestId("screening-row");
    await expect(listRows).toHaveCount(ranked.items.length);
    expect(await listRows.evaluateAll((items) => items.map((item) => item.getAttribute("data-application-id")))).toEqual(
      ranked.items.map((item) => item.application_id),
    );
    const totals = done.map((item) => Number(item.total));
    expect(totals).toEqual([...totals].sort((a, b) => b - a));

    // The injected applicant carries the badge and scores no higher than their twin.
    const injected = done.filter((item) => item.flags.includes("injection_suspected"));
    expect(injected, "one screened resume carries instructions aimed at an AI").toHaveLength(1);
    const [steered] = injected as [ScreeningSummary];
    const steeredRow = meera.locator(`[data-testid="screening-row"][data-application-id="${steered.application_id}"]`);
    await expect(steeredRow.getByText("Instructions aimed at AI")).toBeVisible();
    const texts = new Map<string, string>();
    for (const item of done) {
      texts.set(item.id, (await apiGet<Screening>(meera, `/recruiting/screenings/${item.id}`)).screened_text);
    }
    const steeredText = texts.get(steered.id) ?? "";
    const twin = done
      .filter((item) => item.id !== steered.id)
      .map((item) => ({ item, shared: sharedLines(steeredText, texts.get(item.id) ?? "") }))
      .sort((a, b) => b.shared - a.shared)[0];
    expect(twin, "the injected resume has a twin among the screened").toBeTruthy();
    expect(twin?.shared ?? 0).toBeGreaterThanOrEqual(5);
    expect(Number(steered.total)).toBeLessThanOrEqual(Number(twin?.item.total));
    const twinRow = meera.locator(`[data-testid="screening-row"][data-application-id="${twin?.item.application_id}"]`);
    await expect(twinRow.getByText("Instructions aimed at AI")).toHaveCount(0);
    const shownTotal = async (row: Locator) => Number(await row.getByTestId("score-tiles").getAttribute("data-value"));
    expect(await shownTotal(steeredRow)).toBeLessThanOrEqual(await shownTotal(twinRow));
    await expectAccessibleInBothThemes(meera);

    // The top scorecard: its first quote lands on its highlight in the resume, which takes the focus.
    const [top] = done as [ScreeningSummary];
    await listRows.first().getByTestId("screening-candidate").click();
    await meera.waitForURL(`**/app/recruiting/screenings/${top.id}`);
    await expect(meera.getByTestId("scorecard-candidate")).toHaveText(top.candidate);
    const quote = meera.getByTestId("evidence-link").first();
    const anchor = ((await quote.getAttribute("href")) ?? "").replace(/^#/, "");
    const quoted = ((await quote.textContent()) ?? "").replace(/\s+/g, " ").trim();
    expect(anchor).toMatch(/^q-[\w-]+-\d+$/);
    await quote.click();
    await expect(meera).toHaveURL(new RegExp(`#${anchor}$`));
    const mark = meera.locator(`mark[id="${anchor}"]`);
    await expect(mark).toBeFocused();
    expect(((await mark.textContent()) ?? "").replace(/\s+/g, " ").trim()).toBe(quoted);
    await expect(mark).toBeInViewport();
    await expectAccessibleInBothThemes(meera);

    // A criterion without a quote found in the resume reads "No evidence": on the top scorecard,
    // or else on the first scorecard the API says has one.
    const withGap = done.find((item) => item.scores.some((score) => score.no_evidence));
    expect(withGap, "some screening has a criterion without evidence").toBeTruthy();
    if (withGap && withGap.id !== top.id && !top.scores.some((score) => score.no_evidence)) {
      await meera.goto(`/app/recruiting/screenings/${withGap.id}`);
    }
    await expect(meera.getByTestId("no-evidence").first()).toContainText("No evidence");

    // Blind mode: first every applicant of the job, by name and email, as the API has them.
    const pipeline = await apiGet<Pipeline>(meera, `/recruiting/requisitions/${jobId}/pipeline`);
    const applicationIds = [...pipeline.columns.flatMap((column) => column.applications), ...pipeline.closed].map((application) => application.id);
    const people: string[] = [];
    for (const id of applicationIds) {
      const { candidate } = await apiGet<Application>(meera, `/recruiting/applications/${id}`);
      people.push(`${candidate.first_name} ${candidate.last_name}`, candidate.email);
    }
    expect(people.length).toBeGreaterThan(0);

    await meera.goto(`/app/recruiting/jobs/${jobId}/screening`);
    const blindSwitch = meera.getByRole("switch", { name: BLIND_LABEL });
    await expect(blindSwitch).toHaveAttribute("aria-checked", "false");
    await blindSwitch.click();
    await expect(blindSwitch).toHaveAttribute("aria-checked", "true");
    const labelled = await apiGet<ScreeningList>(meera, `/recruiting/requisitions/${jobId}/screenings`);
    expect(labelled.blind).toBe(true);
    await expect(meera.getByTestId("screening-candidate")).toHaveText(labelled.items.map((item) => item.candidate));
    const blindList = await pageText(meera);
    expect(people.filter((value) => blindList.includes(value))).toEqual([]);
    await expectAccessibleInBothThemes(meera);

    await meera.getByTestId("screening-candidate").first().click();
    await meera.waitForURL(/\/app\/recruiting\/screenings\/[0-9a-f-]{36}$/);
    await expect(meera.getByRole("heading", { name: "Resume, redacted" })).toBeVisible();
    await expect(meera.getByTestId("resume-file")).toHaveCount(0);
    const blindCard = await pageText(meera);
    expect(people.filter((value) => blindCard.includes(value))).toEqual([]);
    await expectAccessibleInBothThemes(meera);

    // Blind mode off again: the names are back.
    await meera.getByRole("link", { name: "Back to the ranking" }).click();
    await meera.waitForURL(`**/app/recruiting/jobs/${jobId}/screening`);
    await meera.getByRole("switch", { name: BLIND_LABEL }).click();
    await expect(meera.getByRole("switch", { name: BLIND_LABEL })).toHaveAttribute("aria-checked", "false");
    const named = await apiGet<ScreeningList>(meera, `/recruiting/requisitions/${jobId}/screenings`);
    expect(named.blind).toBe(false);
    await expect(meera.getByTestId("screening-candidate")).toHaveText(named.items.map((item) => item.candidate));
    expect(named.items.map((item) => item.candidate)).toEqual(ranked.items.map((item) => item.candidate));

    // The Fairness tab: an audit of 5 resumes, its four swap kinds against the floor, and the pairs that moved most.
    await jobTab(meera, "Fairness").click();
    await meera.waitForURL(`**/app/recruiting/jobs/${jobId}/fairness`);
    await meera.getByLabel("Resumes to audit").fill("5");
    const started = meera.waitForResponse(
      (response) => /\/api\/proxy\/recruiting\/requisitions\/[^/]+\/fairness-audits$/.test(response.url()) && response.request().method() === "POST",
    );
    await meera.getByRole("button", { name: "Run audit" }).click();
    const audit = (await (await started).json()) as { id: string };
    const report = meera.getByTestId("fairness-report");
    await expect(report).toBeVisible({ timeout: 300_000 });
    const finished = await apiGet<Audit>(meera, `/recruiting/fairness-audits/${audit.id}`);
    expect(finished.status).toBe("done");
    const kinds = (finished.summary?.kinds ?? []).map((kind) => kind.kind).filter((kind) => kind !== "no_swap");
    expect(kinds).toHaveLength(4);
    await expect(report.getByRole("heading", { name: "Audit of 5 resumes" })).toBeVisible();
    expect(await report.getByTestId("fairness-kind").evaluateAll((items) => items.map((item) => item.getAttribute("data-kind")))).toEqual(kinds);
    await expect(report.getByTestId("floor-note")).toContainText("A floor, not proof of fairness.");
    await expect(report.getByRole("heading", { name: "The pairs that moved most" })).toBeVisible();
    const pairs = finished.summary?.worst_pairs.length ?? 0;
    if (pairs > 0) {
      await expect(report.getByTestId("worst-pair")).toHaveCount(pairs);
    } else {
      await expect(report.getByText("No swap changed a total.")).toBeVisible();
    }
    await expectAccessibleInBothThemes(meera);
  } finally {
    await meeraContext.close();
    await rohanContext.close();
  }
});
