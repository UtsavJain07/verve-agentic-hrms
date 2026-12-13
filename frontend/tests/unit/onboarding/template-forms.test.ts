import { describe, expect, it } from "vitest";

import { toTemplateView } from "@/lib/onboarding/mappers";
import {
  actionTakenBesides,
  emptyTemplateForm,
  emptyTemplateTaskForm,
  templateChanges,
  templateCreateBody,
  templateFieldFor,
  templateFormFor,
  templateFormSchema,
  templateTaskChanges,
  templateTaskFieldFor,
  templateTaskFormFor,
  templateTaskFormSchema,
  type TemplateTaskFormInput,
} from "@/lib/onboarding/template-forms";

import { joinerTemplateSource, leaverTemplateSource } from "../../support/onboarding";

const leavers = toTemplateView(leaverTemplateSource());
const joiners = toTemplateView(joinerTemplateSource());

function problemsOf(result: { success: boolean; error?: { issues: { path: PropertyKey[]; message: string }[] } }): Record<string, string> {
  return Object.fromEntries((result.error?.issues ?? []).map((issue) => [issue.path.join("."), issue.message]));
}

function task(overrides: Partial<TemplateTaskFormInput>): TemplateTaskFormInput {
  return { ...emptyTemplateTaskForm("offboarding"), title: "Collect the badge", ...overrides };
}

describe("the template form", () => {
  it("asks for a name of 3 to 80 characters, and trims it", () => {
    const short = templateFormSchema.safeParse({ ...emptyTemplateForm(), name: " ab " });
    expect(problemsOf(short)).toEqual({ name: "Give the template a name of at least 3 characters." });
    expect(problemsOf(templateFormSchema.safeParse({ ...emptyTemplateForm(), name: "x".repeat(81) }))).toEqual({ name: "Keep the name to 80 characters or fewer." });
    expect(templateFormSchema.parse({ ...emptyTemplateForm(), name: "  Everyone joining  " }).name).toBe("Everyone joining");
  });

  it("sends every department and every type as nothing chosen", () => {
    const values = templateFormSchema.parse({ ...emptyTemplateForm("offboarding"), name: "Everyone leaving" });
    expect(templateCreateBody(values)).toEqual({ name: "Everyone leaving", kind: "offboarding", department_id: null, employment_type: null });
    const narrow = templateFormSchema.parse({ ...emptyTemplateForm(), name: "Design interns", department_id: "dep-design", employment_type: "intern" });
    expect(templateCreateBody(narrow)).toMatchObject({ department_id: "dep-design", employment_type: "intern" });
    expect(templateFormSchema.safeParse({ ...emptyTemplateForm(), name: "Odd one", employment_type: "seasonal" }).success).toBe(false);
  });

  it("edits only the name and whether new checklists use it", () => {
    const form = templateFormFor(joiners);
    expect(form).toEqual({ name: "Engineering joiners", kind: "onboarding", department_id: joiners.department!.id, employment_type: "full_time", active: true });
    expect(templateChanges(joiners, templateFormSchema.parse(form))).toEqual({});
    expect(templateChanges(joiners, templateFormSchema.parse({ ...form, name: "Engineers joining", active: false }))).toEqual({ name: "Engineers joining", active: false });
  });

  it("maps the API's field names onto the form", () => {
    expect([templateFieldFor("name"), templateFieldFor("department_id"), templateFieldFor("version")]).toEqual(["name", "department_id", null]);
  });
});

describe("the template task form", () => {
  const schema = templateTaskFormSchema("offboarding", false);

  it("asks for a title of 3 to 120 characters and keeps the description to 1,000", () => {
    expect(problemsOf(schema.safeParse(task({ title: "ab" })))).toEqual({ title: "Give the task a title of at least 3 characters." });
    expect(problemsOf(schema.safeParse(task({ title: "x".repeat(121) })))).toEqual({ title: "Keep the title to 120 characters or fewer." });
    expect(problemsOf(schema.safeParse(task({ description: "x".repeat(1_001) })))).toEqual({ description: "Keep the description to 1,000 characters or fewer." });
    expect(schema.parse(task({ description: "  " })).description).toBeNull();
  });

  it("turns before, on and after into a signed number of days", () => {
    expect(schema.parse(task({ timing: "before", days: "3" })).due_offset_days).toBe(-3);
    expect(schema.parse(task({ timing: "on", days: "12" })).due_offset_days).toBe(0);
    expect(schema.parse(task({ timing: "after", days: " 180 " })).due_offset_days).toBe(180);
    expect(schema.parse(task({ timing: "before", days: "90" })).due_offset_days).toBe(-90);
  });

  it("keeps the day from 90 before to 180 after", () => {
    expect(problemsOf(schema.safeParse(task({ timing: "after", days: "181" })))).toEqual({ days: "Enter from 1 to 180 days after the day." });
    expect(problemsOf(schema.safeParse(task({ timing: "before", days: "91" })))).toEqual({ days: "Enter from 1 to 90 days before the day." });
    expect(problemsOf(schema.safeParse(task({ timing: "before", days: "0" })))).toEqual({ days: "Enter from 1 to 90 days before the day." });
    for (const days of ["", "two", "-3", "1.5"]) {
      expect(problemsOf(schema.safeParse(task({ timing: "after", days })))).toEqual({ days: "Enter a whole number of days, such as 3." });
    }
  });

  it("lets one IT task of an offboarding template turn the sign-in off, and no other", () => {
    expect(schema.parse(task({ owner_role: "it", revoke_access: true })).action).toBe("revoke_access");
    expect(schema.parse(task({ owner_role: "hr", revoke_access: true })).action).toBeNull();
    expect(templateTaskFormSchema("onboarding", false).parse(task({ owner_role: "it", revoke_access: true })).action).toBeNull();
    expect(templateTaskFormSchema("offboarding", true).parse(task({ owner_role: "it", revoke_access: true })).action).toBeNull();
    // The template's own sign-in task does not count against itself.
    const signIn = leavers.tasks[1]!;
    expect([actionTakenBesides(leavers, signIn.id), actionTakenBesides(leavers, null), actionTakenBesides(joiners, null)]).toEqual([false, true, false]);
  });

  it("fills in from a task, and sends only what changed", () => {
    const signIn = leavers.tasks[1]!;
    const form = templateTaskFormFor(signIn);
    expect(form).toEqual({ title: "Turn the sign-in off", description: "", owner_role: "it", timing: "after", days: "1", revoke_access: true });
    expect(templateTaskFormFor(joiners.tasks[0]!)).toMatchObject({ timing: "before", days: "3" });
    expect(templateTaskFormFor(leavers.tasks[0]!)).toMatchObject({ timing: "on", days: "" });

    const ownSchema = templateTaskFormSchema("offboarding", actionTakenBesides(leavers, signIn.id));
    expect(templateTaskChanges(signIn, ownSchema.parse(form))).toEqual({});
    expect(templateTaskChanges(signIn, ownSchema.parse({ ...form, days: "2", revoke_access: false }))).toEqual({ due_offset_days: 2, action: null });
    expect(templateTaskChanges(signIn, ownSchema.parse({ ...form, description: "Then check the audit log." }))).toEqual({ description: "Then check the audit log." });
  });

  it("maps the API's field names onto the form", () => {
    expect(templateTaskFieldFor("due_offset_days")).toBe("days");
    expect(templateTaskFieldFor("action")).toBe("revoke_access");
    expect([templateTaskFieldFor("sort_order"), templateTaskFieldFor("toString")]).toEqual([null, null]);
  });
});
