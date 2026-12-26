import type { Checklist, ChecklistCard, ChecklistTask, ChecklistTemplate, Department, EmployeeCard, Permission, Role, TemplateTask } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

import { card, ENGINEERING } from "./people";

/*
 * Fixtures for the onboarding tests, shaped like the API's answers. Everyone
 * in them is made up, like everyone in the demo.
 */

/** The API's date in these tests: two days after the joiner's first day. */
export const TODAY = "2027-01-06";

export const CHECKLIST_ID = "0193a7c2-0000-7000-8000-00000000c001";
export const LEAVER_CHECKLIST_ID = "0193a7c2-0000-7000-8000-00000000c002";

const DESIGN = { id: "0193a7c2-0000-7000-8000-00000000a502", name: "Design", hue: 5 };

export const JOINER: EmployeeCard = card({
  id: "0193a7c2-0000-7000-8000-00000000e101",
  code: "EMP-1201",
  name: "Nikhil Rao",
  title: "Backend Engineer",
  tile_color: "#2f6f5e",
  join_date: "2027-01-04",
  work_email: "nikhil.rao@example.com",
});

export const LEAVER: EmployeeCard = card({
  id: "0193a7c2-0000-7000-8000-00000000e102",
  code: "EMP-1088",
  name: "Ananya Iyer",
  title: "Product Designer",
  tile_color: "#8a4b2a",
  department: DESIGN,
  status: "notice",
  work_email: "ananya.iyer@example.com",
});

/** Who closed tasks in HR: a user, as who-fields name one. */
export const HR_PERSON = { id: "0193a7c2-0000-7000-8000-00000000e201", name: "Asha Pillai" };

export const MANAGER: EmployeeCard = card({
  id: "0193a7c2-0000-7000-8000-00000000e202",
  code: "EMP-1010",
  name: "Dev Malhotra",
  title: "Engineering Manager",
  work_email: "dev.malhotra@example.com",
});

let taskNumber = 0;

/** A task of Nikhil's checklist, open and due on the joining day unless `overrides` say otherwise. */
export function taskSource(overrides: Partial<ChecklistTask> = {}): ChecklistTask {
  taskNumber += 1;
  return {
    id: `0193a7c2-0000-7000-8000-${String(taskNumber).padStart(12, "0")}`,
    checklist_id: CHECKLIST_ID,
    kind: "onboarding",
    employee: JOINER,
    title: "Send the welcome email",
    description: null,
    owner_role: "hr",
    assignee: null,
    due_on: "2027-01-04",
    overdue: false,
    action: null,
    status: "open",
    done_by: null,
    done_at: null,
    note: null,
    can_complete: true,
    can_skip: true,
    sort_order: taskNumber,
    version: 1,
    ...overrides,
  };
}

/** Nikhil's onboarding: seven tasks over four owners, two closed and three overdue on TODAY. */
export function joinerTasks(): ChecklistTask[] {
  return [
    taskSource({ title: "Send the welcome email", due_on: "2027-01-01", status: "done", done_by: HR_PERSON, done_at: "2027-01-01T05:30:00Z", can_skip: false }),
    taskSource({ title: "Collect the signed documents", due_on: "2027-01-05", overdue: true }),
    taskSource({ title: "Set up the laptop", owner_role: "it", due_on: "2027-01-04", overdue: true, description: "A laptop with the usual tools, ready on the desk." }),
    taskSource({ title: "Plan the first week", owner_role: "manager", assignee: MANAGER, due_on: "2027-01-04", overdue: true, can_complete: false }),
    taskSource({ title: "Read the handbook", owner_role: "employee", assignee: JOINER, due_on: "2027-01-08", can_complete: false }),
    taskSource({
      title: "Add a profile photo",
      owner_role: "employee",
      assignee: JOINER,
      due_on: "2027-01-05",
      status: "skipped",
      done_by: HR_PERSON,
      done_at: "2027-01-05T10:00:00Z",
      note: "Taken at the office on the first day.",
      can_complete: false,
      can_skip: false,
    }),
    taskSource({ title: "Thirty-day check-in", due_on: "2027-02-03" }),
  ];
}

export function checklistSource(overrides: Partial<Checklist> = {}): Checklist {
  const tasks = joinerTasks();
  return {
    id: CHECKLIST_ID,
    kind: "onboarding",
    status: "active",
    employee: JOINER,
    anchor_date: "2027-01-04",
    application_id: null,
    created_at: "2026-12-20T06:00:00Z",
    created_by: null,
    completed_at: null,
    done: 2,
    total: 7,
    overdue: 3,
    next_task: tasks[2] ?? null,
    tasks,
    version: 3,
    ...overrides,
  };
}

/** Ananya's offboarding: the sign-in task that Verve ticks itself, and two more. */
export function leaverChecklistSource(overrides: Partial<Checklist> = {}): Checklist {
  const leaverTask = (task: Partial<ChecklistTask>) => taskSource({ checklist_id: LEAVER_CHECKLIST_ID, kind: "offboarding", employee: LEAVER, ...task });
  const tasks = [
    leaverTask({ title: "Return the laptop", owner_role: "employee", assignee: LEAVER, due_on: "2027-01-08" }),
    leaverTask({ title: "Turn the sign-in off", owner_role: "it", action: "revoke_access", due_on: "2027-01-09" }),
    leaverTask({ title: "Final settlement", due_on: "2027-02-07" }),
  ];
  return {
    id: LEAVER_CHECKLIST_ID,
    kind: "offboarding",
    status: "active",
    employee: LEAVER,
    anchor_date: "2027-01-08",
    application_id: null,
    created_at: "2026-12-10T06:00:00Z",
    created_by: { id: HR_PERSON.id, name: HR_PERSON.name },
    completed_at: null,
    done: 0,
    total: 3,
    overdue: 0,
    next_task: tasks[0] ?? null,
    tasks,
    version: 1,
    ...overrides,
  };
}

export function checklistCardSource(overrides: Partial<ChecklistCard> = {}): ChecklistCard {
  return {
    id: CHECKLIST_ID,
    kind: "onboarding",
    status: "active",
    employee: JOINER,
    anchor_date: "2027-01-04",
    done: 2,
    total: 7,
    overdue: 3,
    next_task: taskSource({ title: "Set up the laptop", owner_role: "it", due_on: "2027-01-04", overdue: true }),
    ...overrides,
  };
}

/** One of the viewer's open tasks: as every task does, it says whose checklist it is on. */
export function myTaskSource(overrides: Partial<ChecklistTask> = {}): ChecklistTask {
  return taskSource({ title: "Collect the signed documents", due_on: "2027-01-05", overdue: true, ...overrides });
}

function templateTask(templateId: string, id: string, overrides: Partial<TemplateTask>): TemplateTask {
  return {
    id: `0193a7c2-0000-7000-8000-00000000d${id}`,
    template_id: templateId,
    title: "Return the laptop",
    description: null,
    owner_role: "employee",
    due_offset_days: 0,
    action: null,
    sort_order: 1,
    version: 1,
    ...overrides,
  };
}

const LEAVER_TEMPLATE_ID = "0193a7c2-0000-7000-8000-00000000d001";
const JOINER_TEMPLATE_ID = "0193a7c2-0000-7000-8000-00000000d002";

/** The company-wide offboarding template, with the task that turns the sign-in off. */
export function leaverTemplateSource(overrides: Partial<ChecklistTemplate> = {}): ChecklistTemplate {
  return {
    id: LEAVER_TEMPLATE_ID,
    kind: "offboarding",
    name: "Everyone leaving",
    department: null,
    employment_type: null,
    active: true,
    tasks: [
      templateTask(LEAVER_TEMPLATE_ID, "103", { title: "Final settlement", owner_role: "hr", due_offset_days: 30, sort_order: 3 }),
      templateTask(LEAVER_TEMPLATE_ID, "101", { title: "Return the laptop", sort_order: 1 }),
      templateTask(LEAVER_TEMPLATE_ID, "102", { title: "Turn the sign-in off", owner_role: "it", due_offset_days: 1, action: "revoke_access", sort_order: 2 }),
    ],
    version: 3,
    ...overrides,
  };
}

/** Engineering's onboarding template for full-time joiners. */
export function joinerTemplateSource(overrides: Partial<ChecklistTemplate> = {}): ChecklistTemplate {
  return {
    id: JOINER_TEMPLATE_ID,
    kind: "onboarding",
    name: "Engineering joiners",
    department: ENGINEERING,
    employment_type: "full_time",
    active: true,
    tasks: [
      templateTask(JOINER_TEMPLATE_ID, "201", { title: "Set up the laptop", owner_role: "it", due_offset_days: -3, sort_order: 1 }),
      templateTask(JOINER_TEMPLATE_ID, "202", { title: "Pair on a first change", owner_role: "manager", due_offset_days: 5, sort_order: 2 }),
    ],
    version: 1,
    ...overrides,
  };
}

/** The departments a template can be for, as the template dialog lists them. */
export const DEPARTMENTS = [
  { id: ENGINEERING.id, name: ENGINEERING.name },
  { id: DESIGN.id, name: DESIGN.name },
];

/** The departments as GET /departments answers. */
export function departmentSources(): Department[] {
  return [
    { ...ENGINEERING, code: "ENG", head: null, headcount: 42, joining: 0, parent_id: null, version: 1 },
    { ...DESIGN, code: "DES", head: null, headcount: 9, joining: 0, parent_id: null, version: 1 },
  ];
}

/** A viewer with only the role and permissions the onboarding pages look at. */
export function onboardingViewer(role: Role, permissions: Permission[] = role === "hr" || role === "admin" ? ["employee.write"] : []): Viewer {
  return { userId: `user-${role}`, email: `${role}@example.com`, role, permissions, employee: null };
}
