import { expect, test, type Locator, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * Journey 5: hiring, from the careers page to the first onboarding task,
 * with five browsers open at once.
 *
 * Meera (HR) opens the pipeline of the Senior Backend Engineer job and
 * leaves it open. An anonymous visitor finds the job on the careers page
 * and applies with a resume, a PDF built here; the card arrives on Meera's
 * board without a reload, and its drawer shows the text read from the
 * resume. Meera moves the candidate from Applied to Screening with the
 * keyboard and on to Interview by dragging the card; a drop on Hired is
 * refused. Meera schedules an interview with Arjun and Priya, and Kabir (an
 * admin) finds the candidate's invite, with its calendar block, in the email
 * outbox. Priya opens the interview, is told the panel's scorecards stay
 * hidden until Priya's own is in, submits it, and then sees them. Meera
 * moves the candidate to Offer, makes the offer, sends it and records the
 * acceptance, then drops the card on Hired (with motion reduced: the drag
 * keeps working without its springs) and confirms the hire. The new person
 * is in People, and Rohan finds their checklist on the onboarding board and
 * completes its first HR task.
 *
 * Every page the journey visits is audited with axe in both themes, motion
 * reduced while it looks. A hire cannot be undone, so the candidate gets a
 * new name on every run, as the people of Journey 2 do: the demo data is
 * shared and nobody is ever deleted.
 */

const JOB_TITLE = "Senior Backend Engineer";
const ARJUN = "Arjun Mehta";
const PRIYA = "Priya Nair";
const COMPETENCIES = ["Role skills", "Problem solving", "Communication", "Collaboration", "Ownership"] as const;
/** A line of the resume that the drawer must show once the text has been read. */
const RESUME_LINE = "Six years of Python and Postgres, mostly payroll and hiring services.";

// Wide enough for all five pipeline columns side by side, so every column can take a drop.
const WIDE = { width: 1600, height: 900 };

/** Letters only, so the name reads like a name and searches cleanly: "qxbkfzab". */
function uniqueSuffix(): string {
  return Date.now()
    .toString(36)
    .replace(/\d/g, (digit) => "abcdefghij"[Number(digit)] ?? "z");
}

/**
 * A one-page PDF with `lines` of text in Helvetica, built here so no binary
 * file is kept with the tests: the catalog, the page tree, one page, the
 * font and one uncompressed content stream, with a cross-reference table of
 * exact byte offsets.
 */
function resumePdf(lines: readonly string[]): Buffer {
  const escape = (text: string) => text.replace(/[\\()]/g, (character) => `\\${character}`);
  const content = ["BT", "/F1 12 Tf", "72 770 Td", "16 TL", ...lines.map((line) => `(${escape(line)}) Tj T*`), "ET"].join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    `<< /Length ${Buffer.byteLength(content, "latin1")} >>\nstream\n${content}\nendstream`,
  ];
  let pdf = "%PDF-1.7\n";
  const offsets: number[] = [];
  objects.forEach((body, index) => {
    offsets.push(Buffer.byteLength(pdf, "latin1"));
    pdf += `${index + 1} 0 obj\n${body}\nendobj\n`;
  });
  const table = Buffer.byteLength(pdf, "latin1");
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  pdf += offsets.map((offset) => `${String(offset).padStart(10, "0")} 00000 n \n`).join("");
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${table}\n%%EOF\n`;
  return Buffer.from(pdf, "latin1");
}

/** Where `card` is once it has come to rest: a card that just moved, or one its neighbours push aside, springs into place. */
async function restingBox(card: Locator) {
  await card.scrollIntoViewIfNeeded();
  let last = "";
  await expect
    .poll(
      async () => {
        const box = await card.boundingBox();
        const now = box ? [box.x, box.y, box.width, box.height].map(Math.round).join(",") : "";
        const resting = now !== "" && now === last;
        last = now;
        return resting;
      },
      { intervals: [150], timeout: 10_000 },
    )
    .toBe(true);
  return card.boundingBox();
}

/**
 * Drags `card` onto `column` the way a person does: press, travel in steps,
 * let go over the column's middle. The press waits for the card to rest and
 * must land on the card itself: other candidates share the columns, and one
 * still moving could otherwise take it.
 */
async function dragCard(page: Page, card: Locator, column: Locator) {
  const id = await card.getAttribute("data-application-id");
  const from = await restingBox(card);
  const to = await column.boundingBox();
  expect(from, "the card is on screen").not.toBeNull();
  expect(to, "the column is on screen").not.toBeNull();
  if (!from || !to) {
    return;
  }
  const x = from.x + from.width / 2;
  const y = from.y + from.height / 2;
  const pressed = await page.evaluate(
    (point) => document.elementFromPoint(point.x, point.y)?.closest("[data-application-id]")?.getAttribute("data-application-id") ?? null,
    { x, y },
  );
  expect(pressed, "the press lands on the card being dragged").toBe(id);
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 12, y + 12, { steps: 4 });
  await page.mouse.move(to.x + to.width / 2, to.y + Math.min(to.height / 2, 160), { steps: 16 });
  await page.mouse.up();
}

const isMove = (response: { url(): string; request(): { method(): string } }) =>
  /\/api\/proxy\/recruiting\/applications\/[^/]+\/move$/.test(response.url()) && response.request().method() === "POST";

const isSchedule = (response: { url(): string; request(): { method(): string } }) =>
  /\/api\/proxy\/recruiting\/applications\/[^/]+\/interviews$/.test(response.url()) && response.request().method() === "POST";

/** Finds `name` with the panel picker's search box labelled `label`, and puts them on the panel. */
async function addToPanel(scheduler: Locator, label: string, name: string) {
  await scheduler.getByLabel(label, { exact: true }).fill(name);
  await scheduler
    .getByRole("list", { name: "Matching people" })
    .getByRole("button", { name: new RegExp(`^${name}`) })
    .first()
    .click();
  await expect(scheduler.getByRole("list", { name: "The panel" }).getByText(name, { exact: true })).toBeVisible();
}

/**
 * Waits, up to `timeoutMs` in all, for the Resume tab to show `line`. The tab
 * stops asking after 30 seconds and offers "Check again"; if it does that
 * before the text arrives, the button is pressed once and the wait goes on
 * within the same limit.
 */
async function expectResumeText(panel: Locator, line: string, timeoutMs: number) {
  const deadline = Date.now() + timeoutMs;
  const text = panel.getByTestId("resume-text").filter({ hasText: line });
  const waitedOut = panel.getByText("Reading the resume is taking longer than usual.");
  await expect(text.or(waitedOut)).toBeVisible({ timeout: timeoutMs });
  if (!(await text.isVisible())) {
    await panel.getByRole("button", { name: "Check again" }).click();
  }
  await expect(text).toBeVisible({ timeout: Math.max(deadline - Date.now(), 1_000) });
}

/** Reads the onboarding board a page at a time until `tile` is on it: the board starts with the earliest joining days. */
async function revealTile(page: Page, tile: Locator) {
  const more = page.getByRole("button", { name: "Show more checklists" });
  await expect(async () => {
    if ((await tile.count()) === 0 && (await more.count()) > 0 && (await more.isEnabled())) {
      await more.click();
    }
    await expect(tile).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 60_000 });
}

test("A visitor applies on the careers page, Meera hires them through interview and offer, and Rohan starts their onboarding", async ({ browser }) => {
  test.setTimeout(420_000);
  const suffix = uniqueSuffix();
  const firstName = "Tara";
  const lastName = `Test${suffix}`;
  const fullName = `${firstName} ${lastName}`;
  const email = `tara.test${suffix}@example.com`;

  const meeraContext = await browser.newContext({ viewport: WIDE });
  const visitorContext = await browser.newContext();
  const kabirContext = await browser.newContext();
  const priyaContext = await browser.newContext();
  const rohanContext = await browser.newContext();
  const meera = await meeraContext.newPage();
  const visitor = await visitorContext.newPage();
  const kabir = await kabirContext.newPage();
  const priya = await priyaContext.newPage();
  const rohan = await rohanContext.newPage();

  try {
    // Meera opens the job's pipeline and leaves it open, listening for news.
    await chooseDemoPerson(meera, "meera");
    await meera.goto("/app/recruiting");
    await expect(meera.getByRole("heading", { level: 1, name: "Recruiting" })).toBeVisible();
    const jobLink = meera.getByTestId("job-card").getByRole("link", { name: JOB_TITLE, exact: true }).first();
    await expect(jobLink).toBeVisible();
    await expectAccessibleInBothThemes(meera);
    await jobLink.click();
    await meera.waitForURL(/\/app\/recruiting\/jobs\/[0-9a-f-]{36}$/);
    const board = meera.getByTestId("pipeline-board");
    await expect(board).toBeVisible();
    await expectAccessibleInBothThemes(meera);
    await expect(meera.getByTestId("notification-bell")).toHaveAttribute("data-stream", "open", { timeout: 15_000 });
    const card = board.getByTestId("pipeline-card").filter({ hasText: fullName });
    await expect(card).toHaveCount(0);

    // The visitor finds the job on the careers page, in both themes.
    await visitor.goto("/careers");
    await expect(visitor.getByRole("heading", { level: 1, name: "Open jobs" })).toBeVisible();
    // While the jobs stream in, a hidden copy of them can sit in the page for a moment, so only visible ones count.
    await expect(visitor.getByTestId("sandbox-notice").filter({ visible: true })).toBeVisible();
    const listing = visitor.getByTestId("job-card").filter({ visible: true }).getByRole("link", { name: JOB_TITLE, exact: true }).first();
    await expect(listing).toBeVisible();
    await expectAccessibleInBothThemes(visitor);
    await listing.click();
    await visitor.waitForURL(/\/careers\/[0-9a-f-]{36}$/);
    await expect(visitor.getByRole("heading", { level: 1, name: JOB_TITLE })).toBeVisible();
    const form = visitor.getByTestId("apply-form");
    await expect(form).toBeVisible();
    await expectAccessibleInBothThemes(visitor);

    // The visitor applies with a made-up name, an example.com address and the PDF.
    await form.getByLabel("First name", { exact: true }).fill(firstName);
    await form.getByLabel("Last name", { exact: true }).fill(lastName);
    await form.getByLabel("Email", { exact: true }).fill(email);
    await form.getByLabel("Where you are based (optional)").fill("Goa");
    await form.getByLabel("Resume", { exact: true }).setInputFiles({
      name: "tara-resume.pdf",
      mimeType: "application/pdf",
      buffer: resumePdf([fullName, "Backend engineer", RESUME_LINE, "Careful reviewer of other people's code."]),
    });
    await form.getByLabel("Cover note (optional)").fill("I would like to help build the services behind hiring.");
    await form.getByRole("checkbox", { name: /^I agree/ }).check();
    await form.getByRole("button", { name: "Send application" }).click();
    const received = visitor.getByTestId("application-received");
    await expect(received.getByRole("heading", { name: "Application received" })).toBeVisible();
    await expect(received).toContainText(`Thank you, ${firstName}.`);
    await expectAccessibleInBothThemes(visitor);

    // The card arrives on Meera's board, open all along, without a reload.
    await expect(card).toBeVisible({ timeout: 30_000 });
    await expect(card).toHaveAttribute("data-stage", "applied");
    const applicationId = await card.getAttribute("data-application-id");
    expect(applicationId, "the new card's application").toMatch(/^[0-9a-f-]{36}$/);
    test.info().annotations.push({ type: "candidate", description: `${fullName} <${email}>, application ${applicationId}` });

    // Its drawer shows the text read from the resume.
    await card.getByRole("button", { name: fullName, exact: true }).click();
    const drawer = meera.getByRole("dialog", { name: fullName });
    await expect(drawer).toBeVisible();
    await drawer.getByRole("tab", { name: "Resume" }).click();
    await expectResumeText(drawer.getByRole("tabpanel", { name: "Resume" }), RESUME_LINE, 45_000);
    await expectAccessibleInBothThemes(meera);
    await meera.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    // The closed drawer hands focus back to the card's name, a moment after it leaves the page;
    // waiting for that keeps the next key press on the Move button.
    await expect(card.getByRole("button", { name: fullName, exact: true })).toBeFocused();

    const column = (stage: string) => board.locator(`[data-testid="pipeline-column"][data-stage="${stage}"]`);
    const announcement = meera.getByTestId("pipeline-announcement");
    const moveButton = card.getByRole("button", { name: `Move ${fullName}` });

    // Applied → Screening with the keyboard: the card's Move button, then the stage.
    await moveButton.focus();
    await meera.keyboard.press("Enter");
    let moveDialog = meera.getByRole("dialog", { name: `Move ${fullName}` });
    await expect(moveDialog).toBeVisible();
    let moved = meera.waitForResponse(isMove);
    await moveDialog.getByRole("button", { name: "Screening", exact: true }).press("Enter");
    expect((await moved).ok()).toBe(true);
    await expect(announcement).toHaveText(`Moved ${fullName} to Screening.`);
    await expect(card).toHaveAttribute("data-stage", "screening");

    // Screening → Interview by dragging the card onto the column.
    await expect(moveButton).toBeVisible();
    moved = meera.waitForResponse(isMove);
    await dragCard(meera, card, column("interview"));
    expect((await moved).ok()).toBe(true);
    await expect(announcement).toHaveText(`Moved ${fullName} to Interview.`);
    await expect(card).toHaveAttribute("data-stage", "interview");

    // A drop on Hired is refused before there is an accepted offer: the card springs back.
    await expect(moveButton).toBeVisible();
    await dragCard(meera, card, column("hired"));
    await expect(announcement).toHaveText(`${fullName} stays in Interview. Hire from an accepted offer.`);
    await expect(card).toHaveAttribute("data-stage", "interview");

    // Meera schedules an interview with Arjun and Priya from the drawer.
    await card.getByRole("button", { name: fullName, exact: true }).click();
    await expect(drawer).toBeVisible();
    await drawer.getByRole("tab", { name: "Interviews" }).click();
    await drawer.getByRole("button", { name: "Schedule interview" }).click();
    const scheduler = meera.getByRole("dialog", { name: "Schedule an interview" });
    await expect(scheduler).toBeVisible();
    await scheduler.getByLabel("Kind of interview").selectOption({ label: "Technical interview" });
    await addToPanel(scheduler, "Add the panel", ARJUN);
    await addToPanel(scheduler, "Add someone else", PRIYA);
    await expectAccessibleInBothThemes(meera);
    const scheduled = meera.waitForResponse(isSchedule);
    await scheduler.getByRole("button", { name: "Schedule interview" }).click();
    const scheduledResponse = await scheduled;
    expect(scheduledResponse.status()).toBe(201);
    const interviewId = ((await scheduledResponse.json()) as { id: string }).id;
    await expect(scheduler).toBeHidden();
    await expect(drawer.getByTestId("application-interview")).toHaveCount(1);
    await meera.keyboard.press("Escape");
    await expect(drawer).toBeHidden();

    // Kabir finds the candidate's invite, with its calendar block, in the email outbox.
    await chooseDemoPerson(kabir, "kabir");
    await kabir.goto("/app/admin/emails");
    await expect(kabir.getByRole("heading", { level: 1, name: "Email outbox" })).toBeVisible();
    const invite = kabir.getByTestId("outbox-email").filter({ visible: true }).filter({ hasText: `To ${email}` }).filter({ hasText: "Interview scheduled" });
    // The background worker writes the outbox, so it is read again until the invite is there.
    await expect(async () => {
      await kabir.reload();
      await expect(invite).toHaveCount(1, { timeout: 2_000 });
    }).toPass({ timeout: 60_000 });
    await invite.locator("summary").click();
    const body = invite.locator("pre");
    await expect(body).toContainText("BEGIN:VCALENDAR");
    await expect(body).toContainText("METHOD:REQUEST");
    await expect(body).toContainText(`UID:${interviewId}@example.com`);
    await expectAccessibleInBothThemes(kabir);

    // Priya opens the interview: the panel's scorecards stay hidden until Priya's own is in.
    await chooseDemoPerson(priya, "priya");
    await priya.goto("/app/recruiting/interviews");
    const row = priya.locator(`[data-testid="interview-row"][data-interview-id="${interviewId}"]`);
    await expect(row).toBeVisible();
    await expectAccessibleInBothThemes(priya);
    await row.getByRole("link").click();
    await priya.waitForURL(new RegExp(`/app/recruiting/interviews/${interviewId}$`));
    const hidden = priya.getByTestId("scorecards-hidden");
    await expect(hidden).toBeVisible();
    const scorecard = priya.getByTestId("scorecard-form");
    await expect(scorecard).toBeVisible();
    await expectAccessibleInBothThemes(priya);

    // Each choice is a native radio inside a styled label, which is what a person clicks.
    for (const competency of COMPETENCIES) {
      const scale = scorecard.getByRole("group", { name: competency });
      await scale.getByText("3 Meets the bar", { exact: true }).click();
      await expect(scale.getByRole("radio", { name: "3 Meets the bar" })).toBeChecked();
    }
    const recommendation = scorecard.getByRole("group", { name: "Your recommendation" });
    await recommendation.getByText("Yes", { exact: true }).click();
    await expect(recommendation.getByRole("radio", { name: "Yes", exact: true })).toBeChecked();
    await scorecard.getByLabel("Notes").fill("Clear about trade-offs, and wrote tidy, tested code under time pressure.");
    await scorecard.getByRole("button", { name: "Submit scorecard" }).click();
    const confirmScorecard = priya.getByRole("alertdialog", { name: `Submit your scorecard for ${fullName}?` });
    await expect(confirmScorecard).toBeVisible();
    await confirmScorecard.getByRole("button", { name: "Submit scorecard" }).click();
    await expect(confirmScorecard).toBeHidden();
    await expect(priya.getByText("Your scorecard is in.", { exact: false })).toBeVisible();
    await expect(hidden).toHaveCount(0);
    await expect(priya.getByTestId("scorecard-aggregate")).toBeVisible();
    await expect(priya.getByTestId("scorecard").first()).toBeVisible();
    await expectAccessibleInBothThemes(priya);

    // Meera moves the candidate to Offer.
    await moveButton.click();
    moveDialog = meera.getByRole("dialog", { name: `Move ${fullName}` });
    await expect(moveDialog).toBeVisible();
    moved = meera.waitForResponse(isMove);
    await moveDialog.getByRole("button", { name: "Offer", exact: true }).click();
    expect((await moved).ok()).toBe(true);
    await expect(announcement).toHaveText(`Moved ${fullName} to Offer.`);
    await expect(card).toHaveAttribute("data-stage", "offer");

    // Makes the offer from the job's terms, sends it, and records the acceptance.
    await card.getByRole("button", { name: fullName, exact: true }).click();
    await expect(drawer).toBeVisible();
    await drawer.getByRole("tab", { name: "Offer" }).click();
    await drawer.getByRole("button", { name: "Make an offer" }).click();
    const composer = drawer.getByTestId("offer-composer");
    await expect(composer).toBeVisible();
    await composer.getByLabel("Annual CTC").fill("1850000");
    await expectAccessibleInBothThemes(meera);
    await composer.getByRole("button", { name: "Save draft" }).click();
    await expect(drawer.getByTestId("letter-preview")).toBeVisible();
    const actions = drawer.getByTestId("offer-actions");

    await actions.getByRole("button", { name: "Send offer" }).click();
    const confirmSend = meera.getByRole("alertdialog", { name: `Send the offer to ${fullName}?` });
    await expect(confirmSend).toBeVisible();
    await expectAccessibleInBothThemes(meera);
    await confirmSend.getByRole("button", { name: "Send offer" }).click();
    await expect(confirmSend).toBeHidden();

    await actions.getByRole("button", { name: "Record acceptance" }).click();
    const confirmAccept = meera.getByRole("alertdialog", { name: `Record ${fullName}'s acceptance?` });
    await confirmAccept.getByRole("button", { name: "Record acceptance" }).click();
    await expect(confirmAccept).toBeHidden();
    await expect(actions.getByRole("button", { name: "Record acceptance" })).toHaveCount(0);
    await meera.keyboard.press("Escape");
    await expect(drawer).toBeHidden();

    // Meera drops the card on Hired, with motion reduced, and confirms the hire. The card shows the
    // accepted offer once the board has read the pipeline again, and only then may Hired take it.
    await expect(card).toContainText("Offer accepted", { timeout: 15_000 });
    await meera.emulateMedia({ reducedMotion: "reduce" });
    await expect(moveButton).toBeVisible();
    await dragCard(meera, card, column("hired"));
    const hireDialog = meera.getByTestId("hire-dialog");
    await expect(hireDialog.getByRole("heading", { name: `Hire ${fullName}` })).toBeVisible();
    await expect(hireDialog.getByLabel("Work email")).not.toHaveValue("");
    await expectAccessibleInBothThemes(meera);
    await hireDialog.getByTestId("confirm-hire").click();
    await expect(hireDialog.getByRole("heading", { name: `${fullName} is hired` })).toBeVisible();
    const profileHref = await hireDialog.getByRole("link", { name: `Open ${fullName}'s profile` }).getAttribute("href");
    const checklistHref = await hireDialog.getByRole("link", { name: "Open the onboarding checklist" }).getAttribute("href");
    const employeeId = /^\/app\/people\/([0-9a-f-]{36})$/.exec(profileHref ?? "")?.[1];
    const checklistId = /^\/app\/onboarding\/([0-9a-f-]{36})$/.exec(checklistHref ?? "")?.[1];
    expect(employeeId, "the new person's profile").toBeTruthy();
    expect(checklistId, "the new person's checklist").toBeTruthy();
    await expectAccessibleInBothThemes(meera);
    await hireDialog.getByRole("button", { name: "Done" }).click();
    await expect(hireDialog).toBeHidden();
    await expect(card).toHaveAttribute("data-stage", "hired");

    // The new person is in People.
    await meera.goto("/app/people");
    await meera.getByRole("searchbox", { name: "Search people" }).fill(lastName);
    const person = meera.getByRole("link", { name: fullName });
    await expect(person).toHaveAttribute("href", `/app/people/${employeeId}`);
    await expectAccessibleInBothThemes(meera);

    // Rohan finds their checklist on the onboarding board.
    await chooseDemoPerson(rohan, "rohan");
    await rohan.goto("/app/onboarding");
    await expect(rohan.getByRole("heading", { level: 1, name: "Onboarding" })).toBeVisible();
    const whose = rohan.getByRole("group", { name: "Whose checklists" });
    await whose.getByText("Joining", { exact: true }).click();
    await expect(whose.getByRole("radio", { name: "Joining" })).toBeChecked();
    const tile = rohan.locator(`[data-testid="checklist-tile"][data-checklist-id="${checklistId}"]`);
    await revealTile(rohan, tile);
    await expect(tile.getByRole("heading", { name: fullName })).toBeVisible();
    await expectAccessibleInBothThemes(rohan);

    // And completes its first HR task, with a note.
    await tile.getByRole("link", { name: fullName }).click();
    await rohan.waitForURL(new RegExp(`/app/onboarding/${checklistId}$`));
    await expect(rohan.getByRole("heading", { level: 2, name: fullName })).toBeVisible();
    const firstHrTask = rohan.locator('[data-testid="task-group"][data-owner="hr"] [data-testid="task-row"]').first();
    await expect(firstHrTask).toHaveAttribute("data-status", "open");
    const taskId = await firstHrTask.getAttribute("data-task-id");
    const task = rohan.locator(`[data-testid="task-row"][data-task-id="${taskId}"]`);
    await expectAccessibleInBothThemes(rohan);
    await task.getByRole("button", { name: /^Complete “/ }).click();
    const note = rohan.getByRole("dialog", { name: "Complete this task" });
    await expect(note).toBeVisible();
    await expectAccessibleInBothThemes(rohan);
    await note.getByLabel("Note (optional)").fill("Done before the first day, as planned.");
    await note.getByRole("button", { name: "Complete task" }).click();
    await expect(note).toBeHidden();
    await expect(task).toHaveAttribute("data-status", "done");
    await expect(task).toContainText("Done before the first day, as planned.");
    await expectAccessibleInBothThemes(rohan);
  } finally {
    await meeraContext.close();
    await visitorContext.close();
    await kabirContext.close();
    await priyaContext.close();
    await rohanContext.close();
  }
});
