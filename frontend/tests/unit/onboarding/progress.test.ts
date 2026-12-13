import { describe, expect, it } from "vitest";

import { editsTemplates, taskActions } from "@/lib/onboarding/access";
import { asStatusFilter, checklistsParams, DEFAULT_BOARD_FILTERS, emptyBoardText } from "@/lib/onboarding/board";
import { toChecklistView, toTaskView } from "@/lib/onboarding/mappers";
import {
  anchorText,
  closedCount,
  closedText,
  dueOffsetText,
  dueText,
  formatOfficeDay,
  groupByOwner,
  ownerText,
  progressText,
} from "@/lib/onboarding/progress";
import { noteProblem, noteValue } from "@/lib/onboarding/tasks";

import { checklistSource, MANAGER, onboardingViewer, taskSource, TODAY } from "../../support/onboarding";

const tasks = toChecklistView(checklistSource()).tasks;
const titles = (list: readonly { title: string }[]) => list.map((task) => task.title);

describe("a checklist's progress", () => {
  it("counts done and skipped tasks as closed", () => {
    expect(closedCount(tasks)).toBe(2);
    expect(tasks).toHaveLength(7);
    expect(closedCount(tasks.filter((task) => task.ownerRole === "employee"))).toBe(1);
  });

  it("groups tasks by owner, HR first and the person last, each by due date and then the template's order", () => {
    const groups = groupByOwner(tasks);
    expect(groups.map((group) => group.role)).toEqual(["hr", "it", "manager", "employee"]);
    expect(titles(groups[0]!.tasks)).toEqual(["Send the welcome email", "Collect the signed documents", "Thirty-day check-in"]);
    expect(titles(groups[3]!.tasks)).toEqual(["Add a profile photo", "Read the handbook"]);
    expect(groupByOwner(tasks.filter((task) => task.ownerRole === "hr")).map((group) => group.role)).toEqual(["hr"]);

    const sameDay = [toTaskView(taskSource({ title: "Second", sort_order: 2 })), toTaskView(taskSource({ title: "First", sort_order: 1 }))];
    expect(titles(groupByOwner(sameDay)[0]!.tasks)).toEqual(["First", "Second"]);
  });

  it("says how far along it is", () => {
    expect(progressText(2, 7)).toBe("2 of 7 tasks closed");
    expect(progressText(1, 1)).toBe("1 of 1 task closed");
    expect(progressText(0, 0)).toBe("No tasks yet");
  });
});

describe("dates in words", () => {
  it("counts a template task's day from the joining or last working day", () => {
    expect(dueOffsetText(-3, "onboarding")).toBe("3 days before the joining day");
    expect(dueOffsetText(0, "onboarding")).toBe("On the joining day");
    expect(dueOffsetText(0, "offboarding")).toBe("On the last working day");
    expect(dueOffsetText(1, "offboarding")).toBe("1 day after the last working day");
    expect(dueOffsetText(-1, "offboarding")).toBe("1 day before the last working day");
  });

  it("says when a task is due, nearby days by name", () => {
    expect(dueText(TODAY, TODAY)).toBe("Due today");
    expect(dueText("2027-01-07", TODAY)).toBe("Due tomorrow");
    expect(dueText("2027-01-05", TODAY)).toBe("Due yesterday");
    expect(dueText("2027-02-03", TODAY)).toBe("Due 3 Feb 2027");
  });

  it("names the joining or last working day as past or still to come", () => {
    expect(anchorText("onboarding", "2027-01-11", TODAY)).toBe("Joins 11 Jan 2027");
    expect(anchorText("onboarding", "2027-01-04", TODAY)).toBe("Joined 4 Jan 2027");
    expect(anchorText("offboarding", TODAY, TODAY)).toBe("Last working day 6 Jan 2027");
    expect(anchorText("offboarding", "2027-01-05", TODAY)).toBe("Left 5 Jan 2027");
  });

  it("shows a moment as the office's date", () => {
    // 20:00 UTC is 01:30 the next morning in India.
    expect(formatOfficeDay("2027-01-04T20:00:00Z")).toBe("5 Jan 2027");
    expect(formatOfficeDay("not a time")).toBe("not a time");
  });
});

describe("who and what on a task", () => {
  it("says who closed a task and when, the system as Verve", () => {
    expect(closedText(tasks[0]!)).toBe("Done by Asha Pillai on 1 Jan 2027");
    expect(closedText(tasks.find((task) => task.status === "skipped")!)).toBe("Skipped by Asha Pillai on 5 Jan 2027");
    expect(closedText(toTaskView(taskSource({ status: "done", done_at: "2027-01-09T19:00:00Z" })))).toBe("Done by Verve on 10 Jan 2027");
    expect(closedText(tasks[1]!)).toBeNull();
  });

  it("names whom a task falls to: its assignee, or the group", () => {
    expect(ownerText(toTaskView(taskSource({ owner_role: "manager", assignee: MANAGER })))).toBe("Dev Malhotra");
    expect(ownerText(toTaskView(taskSource({ owner_role: "it" })))).toBe("Any admin");
    expect(ownerText(toTaskView(taskSource({ owner_role: "hr" })))).toBe("Anyone in HR");
    // A joiner without a manager: the manager's tasks fall to HR.
    expect(ownerText(toTaskView(taskSource({ owner_role: "manager" })))).toBe("Anyone in HR");
  });
});

describe("what the viewer may do", () => {
  const open = toTaskView(taskSource());
  const done = toTaskView(taskSource({ status: "done", done_at: "2027-01-05T05:00:00Z" }));

  it("offers complete and skip on open tasks and reopen on closed ones, as the API allows each", () => {
    expect(taskActions(open, "active")).toEqual({ complete: true, reopen: false, skip: true });
    expect(taskActions({ ...open, canSkip: false }, "active")).toEqual({ complete: true, reopen: false, skip: false });
    expect(taskActions({ ...open, canComplete: false, canSkip: false }, "active")).toEqual({ complete: false, reopen: false, skip: false });
    expect(taskActions(done, "completed")).toEqual({ complete: false, reopen: true, skip: false });
  });

  it("offers nothing on a cancelled checklist, or on the task Verve ticks itself", () => {
    expect(taskActions(open, "cancelled")).toEqual({ complete: false, reopen: false, skip: false });
    expect(taskActions({ ...open, action: "revoke_access" }, "active")).toEqual({ complete: false, reopen: false, skip: false });
  });

  it("lets HR and admins edit templates", () => {
    expect([editsTemplates(onboardingViewer("hr")), editsTemplates(onboardingViewer("admin")), editsTemplates(onboardingViewer("employee"))]).toEqual([true, true, false]);
  });

  it("asks for a note to skip, and keeps notes short", () => {
    expect(noteProblem("skip", "  ")).toBe("Say why this task is not needed.");
    expect(noteProblem("complete", "")).toBeNull();
    expect(noteProblem("complete", "x".repeat(501))).toBe("Keep the note to 500 characters or fewer.");
    expect(noteProblem("skip", "x".repeat(500))).toBeNull();
    expect([noteValue("  "), noteValue(" Sent by post. ")]).toEqual([null, "Sent by post."]);
  });
});

describe("the board's filters", () => {
  it("open on checklists in progress, and ask for no filter where they say all", () => {
    expect(checklistsParams(DEFAULT_BOARD_FILTERS)).toEqual({ status: "active" });
    expect(checklistsParams({ kind: "offboarding", status: "all" })).toEqual({ kind: "offboarding" });
    expect(asStatusFilter("completed")).toBe("completed");
    expect(asStatusFilter("archived")).toBe("active");
  });

  it("say what is missing when nothing matches", () => {
    expect(emptyBoardText(DEFAULT_BOARD_FILTERS)).toBe("No checklist is in progress.");
    expect(emptyBoardText({ kind: "offboarding", status: "completed" })).toBe("No checklist is completed yet for people leaving.");
    expect(emptyBoardText({ kind: "onboarding", status: "all" })).toBe("There are no checklists yet for people joining.");
  });
});
