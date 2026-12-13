import { describe, expect, it } from "vitest";

import { toChecklistCardView, toChecklistView, toMyTaskView, toTemplateView } from "@/lib/onboarding/mappers";

import {
  CHECKLIST_ID,
  checklistCardSource,
  checklistSource,
  HR_PERSON,
  JOINER,
  joinerTemplateSource,
  LEAVER,
  LEAVER_CHECKLIST_ID,
  leaverTemplateSource,
  myTaskSource,
  taskSource,
} from "../../support/onboarding";

const nikhil = { id: JOINER.id, name: "Nikhil Rao", tileColor: "#2f6f5e", title: "Backend Engineer", department: "Engineering" };

describe("the onboarding mappers", () => {
  it("turn a board card into a tile's view, the next task by its title and day", () => {
    expect(toChecklistCardView(checklistCardSource())).toEqual({
      id: CHECKLIST_ID,
      kind: "onboarding",
      status: "active",
      person: nikhil,
      anchorDate: "2027-01-04",
      done: 2,
      total: 7,
      overdue: 3,
      nextTask: { title: "Set up the laptop", dueOn: "2027-01-04" },
    });
    expect(toChecklistCardView(checklistCardSource({ next_task: null })).nextTask).toBeNull();
  });

  it("keep a checklist's counts and its tasks in the API's order, with who closed them and what the viewer may do", () => {
    const checklist = toChecklistView(checklistSource());
    expect(checklist).toMatchObject({ person: nikhil, completedAt: null, done: 2, total: 7, overdue: 3 });
    expect(checklist.tasks.map((task) => task.title)[0]).toBe("Send the welcome email");
    expect(checklist.tasks[0]).toMatchObject({ status: "done", doneBy: HR_PERSON, doneAt: "2027-01-01T05:30:00Z", canComplete: true, canSkip: false, assignee: null });
    expect(checklist.tasks[1]).toMatchObject({ overdue: true, canSkip: true });
    // An assignee is a whole employee card; the task keeps who they are.
    expect(checklist.tasks[3]).toMatchObject({ ownerRole: "manager", assignee: { name: "Dev Malhotra" }, canComplete: false });
  });

  it("read empty text as nothing", () => {
    const task = toChecklistView(checklistSource({ tasks: [taskSource({ description: "", note: "" })] })).tasks[0];
    expect(task).toMatchObject({ description: null, note: null, action: null, doneBy: null, doneAt: null });
  });

  it("give each of my tasks its checklist and person", () => {
    expect(toMyTaskView(myTaskSource())).toMatchObject({ title: "Collect the signed documents", checklistId: CHECKLIST_ID, kind: "onboarding", person: nikhil, overdue: true });
    expect(toMyTaskView(myTaskSource({ checklist_id: LEAVER_CHECKLIST_ID, kind: "offboarding", employee: LEAVER }))).toMatchObject({
      checklistId: LEAVER_CHECKLIST_ID,
      kind: "offboarding",
      person: { name: "Ananya Iyer", department: "Design" },
    });
  });

  it("put a template's tasks in the template's order", () => {
    const template = toTemplateView(leaverTemplateSource());
    expect(template.tasks.map((task) => task.title)).toEqual(["Return the laptop", "Turn the sign-in off", "Final settlement"]);
    expect(template).toMatchObject({ kind: "offboarding", department: null, employmentType: null, active: true, version: 3 });
    expect(template.tasks[1]).toMatchObject({ ownerRole: "it", dueOffsetDays: 1, action: "revoke_access" });
    expect(toTemplateView(joinerTemplateSource())).toMatchObject({ department: { name: "Engineering" }, employmentType: "full_time" });
  });
});
