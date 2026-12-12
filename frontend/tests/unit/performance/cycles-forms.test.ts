import { describe, expect, it } from "vitest";

import {
  calibrationCycle,
  currentCycle,
  cycleChanges,
  cycleDates,
  cycleFieldFor,
  cycleFormFor,
  cycleFormSchema,
  emptyCycleForm,
  newestFirst,
  suggestedDues,
} from "@/lib/performance/cycles";
import {
  createdGoalView,
  emptyGoalForm,
  goalChanges,
  goalFieldFor,
  goalFormFor,
  goalFormSchema,
  keyResultFieldFor,
  reviewProblems,
  withGoalPatch,
  withKeyResultChange,
  withNewKeyResult,
  type GoalFormInput,
} from "@/lib/performance/forms";
import { gradeChoices } from "@/lib/performance/grades";
import { toCycleView, toGoalView, toPersonView } from "@/lib/performance/mappers";

import { cycleSource, employee, goalSource, keyResultSource } from "../../support/talent";

const h1 = toCycleView(cycleSource("c-h1", { name: "H1 2026", kind: "h1", starts_on: "2026-01-01", ends_on: "2026-06-30", status: "closed" }));
const h2 = toCycleView(cycleSource("c-h2", { status: "active" }));
const draft = toCycleView(cycleSource("c-next", { name: "H1 2027", kind: "h1", year: 2027, status: "draft", ...cycleDates("h1", 2027) }));

describe("review cycles", () => {
  it("knows each half's usual dates", () => {
    expect(cycleDates("h1", 2027)).toEqual({ starts_on: "2027-01-01", ends_on: "2027-06-30", self_due: "2027-06-15", manager_due: "2027-06-30" });
    expect(cycleDates("h2", 2026).ends_on).toBe("2026-12-31");
  });

  it("sorts newest first and picks the cycles the pages open on", () => {
    expect(newestFirst([h1, draft, h2]).map((cycle) => cycle.name)).toEqual(["H1 2027", "H2 2026", "H1 2026"]);
    expect(currentCycle([h1, h2, draft])?.name).toBe("H2 2026");
    expect(currentCycle([h1, draft])?.name).toBe("H1 2026");
    expect(currentCycle([])).toBeNull();
    expect(calibrationCycle([h1, h2, draft])?.name).toBe("H1 2026");
    expect(calibrationCycle([h2, draft])?.name).toBe("H2 2026");
    expect(calibrationCycle([draft])).toBeNull();
  });

  it("suggests the half after the newest cycle, or the half today is in", () => {
    expect(emptyCycleForm("2026-12-10", [h1, h2])).toEqual({ name: "H1 2027", kind: "h1", year: "2027", self_due: "2027-06-15", manager_due: "2027-06-30" });
    expect(emptyCycleForm("2026-12-10", [h1])).toMatchObject({ name: "H2 2026", kind: "h2", year: "2026" });
    expect(emptyCycleForm("2026-03-02", [])).toMatchObject({ name: "H1 2026", kind: "h1" });
  });

  it("checks the dates' order as the API does", () => {
    const valid = { ...cycleFormFor(h2) };
    expect(cycleFormSchema.safeParse(valid).success).toBe(true);
    const issues = (input: typeof valid) => cycleFormSchema.safeParse(input).error?.issues.map((issue) => [issue.path.join("."), issue.message]);
    expect(issues({ ...valid, self_due: "2026-06-30" })).toContainEqual(["self_due", "Self reviews cannot be due before the half year starts."]);
    expect(issues({ ...valid, self_due: "2026-07-01", manager_due: "2026-07-01" })).toBeUndefined();
    expect(issues({ ...valid, manager_due: "2026-12-01" })).toContainEqual(["manager_due", "Manager reviews are due on or after the self reviews."]);
    expect(issues({ ...valid, year: "26" })).toContainEqual(["year", "Enter a year such as 2026."]);
    expect(issues({ ...valid, name: "H2" })).toContainEqual(["name", "Give the cycle a name, such as H2 2026."]);
  });

  it("suggests the usual due dates once the year is a year", () => {
    expect(suggestedDues("h1", "2027")).toEqual({ self_due: "2027-06-15", manager_due: "2027-06-30" });
    expect(suggestedDues("h2", "202")).toBeNull();
    expect(suggestedDues("h2", "1999")).toBeNull();
  });

  it("sends only the changed name and due dates of a draft", () => {
    const values = cycleFormSchema.parse({ ...cycleFormFor(draft), self_due: "2027-06-20", name: "First half 2027" });
    expect(cycleChanges(draft, values)).toEqual({ name: "First half 2027", self_due: "2027-06-20" });
    expect(cycleChanges(draft, cycleFormSchema.parse(cycleFormFor(draft)))).toEqual({});
    expect(cycleFieldFor("manager_due")).toBe("manager_due");
    expect(cycleFieldFor("status")).toBeNull();
  });
});

describe("reviews before sending", () => {
  it("asks for a rating and enough words", () => {
    expect(reviewProblems(null, "")).toEqual({
      rating: "Choose a rating.",
      text: "Write at least 20 characters, so the rating has its reasons.",
    });
    expect(reviewProblems(4, "A careful, steady half year of work.")).toEqual({});
    expect(reviewProblems(4, "x".repeat(5_001)).text).toBe("Keep this to 5,000 characters or fewer.");
  });
});

describe("the goal drawer", () => {
  const goal = toGoalView(
    goalSource("g1", {
      key_results: [keyResultSource("kr-1", { title: "Questions answered within a day", start_value: "0.00", target_value: "10.00", version: 3 })],
      version: 2,
    }),
  );

  function values(input: Partial<GoalFormInput>) {
    return goalFormSchema.parse({ ...goalFormFor(goal), ...input });
  }

  it("starts a new goal with one key result to fill in", () => {
    expect(emptyGoalForm("emp-priya-nair", "c-h2")).toMatchObject({ employee_id: "emp-priya-nair", cycle_id: "c-h2", status: "active", key_results: [{ id: null }] });
    expect(goalFormSchema.safeParse(emptyGoalForm("emp-priya-nair", null)).success).toBe(false);
  });

  it("refuses a key result whose target is its start", () => {
    const result = goalFormSchema.safeParse({ ...goalFormFor(goal), key_results: [{ id: null, title: "Flat line", start: "5", target: "5.0", unit: "" }] });
    expect(result.error?.issues.map((issue) => issue.path.join("."))).toContain("key_results.0.target");
  });

  it("sends nothing when nothing changed, comparing numbers as numbers", () => {
    expect(goalChanges(goal, values({}))).toEqual({ goal: {}, created: [], updated: [] });
    const sameNumbers = values({ key_results: [{ id: "kr-1", title: "Questions answered within a day", start: "0", target: "10.0", unit: "questions" }] });
    expect(goalChanges(goal, sameNumbers).updated).toEqual([]);
  });

  it("sends the changed fields, the new key results and the changed ones, with their rows", () => {
    const changes = goalChanges(
      goal,
      values({
        title: "Make payroll questions rarer",
        due_on: "",
        status: "done",
        key_results: [
          { id: "kr-1", title: "Questions answered within a day", start: "0", target: "12.50", unit: "questions" },
          { id: null, title: "Explainer read by most", start: "0", target: "80", unit: "%" },
        ],
      }),
    );
    expect(changes.goal).toEqual({ title: "Make payroll questions rarer", due_on: null, status: "done" });
    expect(changes.created).toEqual([{ index: 1, fields: { title: "Explainer read by most", start_value: "0", target_value: "80", unit: "%" } }]);
    expect(changes.updated).toEqual([{ index: 0, id: "kr-1", version: 3, patch: { target_value: "12.50" } }]);
  });

  it("keeps a record of what the API has, so trying again sends only the rest", () => {
    const owner = toPersonView(employee("Priya Nair"));
    const typed = goalFormSchema.parse({
      ...emptyGoalForm(owner.id, "c-h2"),
      title: "Ship the payslip explainer",
      key_results: [{ id: null, title: "Explainer live", start: "0", target: "1", unit: "" }],
    });
    let saved = createdGoalView(typed, owner, { id: "g-new", version: 1 });
    expect(goalChanges(saved, typed).goal).toEqual({});
    expect(goalChanges(saved, typed).created).toHaveLength(1);

    saved = withNewKeyResult(saved, { title: "Explainer live", start_value: "0", target_value: "1", unit: null }, { id: "kr-new", version: 1 });
    const retried = { ...typed, key_results: [{ ...typed.key_results[0]!, id: "kr-new" }] };
    expect(goalChanges(saved, retried)).toEqual({ goal: {}, created: [], updated: [] });

    const patched = withGoalPatch(saved, { title: "Ship it", cycle_id: null }, 2);
    expect(patched).toMatchObject({ title: "Ship it", cycleId: null, version: 2 });
    const changed = withKeyResultChange(patched, { index: 0, id: "kr-new", version: 1, patch: { target_value: "2", unit: "launch" } }, 2);
    expect(changed.keyResults[0]).toMatchObject({ target: 2, unit: "launch", version: 2 });
  });

  it("places the API's complaints on the drawer's fields", () => {
    expect(goalFieldFor("due_on")).toBe("due_on");
    expect(goalFieldFor("progress")).toBeNull();
    expect(keyResultFieldFor("target_value")).toBe("target");
    expect(keyResultFieldFor("constructor")).toBeNull();
  });
});

describe("the grade ladder", () => {
  const ladder = [
    { code: "L3", name: "Senior engineer", rank: 3 },
    { code: "L1", name: "L1", rank: 1 },
  ];

  it("offers the ladder lowest rank first", () => {
    expect(gradeChoices(ladder)).toEqual([
      { value: "L1", label: "L1" },
      { value: "L3", label: "L3 · Senior engineer" },
    ]);
  });

  it("keeps a current grade that is not on the ladder, marked", () => {
    expect(gradeChoices(ladder, "Contractor").at(-1)).toEqual({ value: "Contractor", label: "Contractor (not on the ladder)" });
    expect(gradeChoices(ladder, "L3")).toHaveLength(2);
  });
});
