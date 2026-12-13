import { describe, expect, it } from "vitest";

import { toRequisitionView } from "@/lib/recruiting/mappers";
import {
  emptyRequisitionForm,
  requisitionChanges,
  requisitionFieldFor,
  requisitionFormFor,
  requisitionFormSchema,
  toRequisitionFields,
  type RequisitionFormContext,
  type RequisitionFormInput,
} from "@/lib/recruiting/requisition-form";

import { requisitionSource } from "../../support/recruiting";

const LADDER = [
  { code: "L3", name: "Engineer", rank: 3 },
  { code: "L4", name: "Senior engineer", rank: 4 },
  { code: "L5", name: "Staff engineer", rank: 5 },
];
const NEW_JOB: RequisitionFormContext = { grades: LADDER, hired: 0 };
const ARJUN = { id: "emp-arjun-mehta", name: "Arjun Mehta", code: "VRV-0004", title: "Engineering Manager", tile_color: "#3c8c64" };
const MEERA = { id: "emp-meera-iyer", name: "Meera Iyer", code: "VRV-0003", title: "HR Lead", tile_color: "#b04a2e" };

const filled: RequisitionFormInput = {
  ...emptyRequisitionForm(ARJUN),
  title: "  Senior Backend Engineer ",
  department_id: "dept-engineering",
  location_id: "loc-bengaluru",
  grade_from: "L4",
  grade_to: "L5",
  openings: "2",
  description_md: "Build and run the services behind payroll and hiring.\n",
};

/** The form's complaints as [field, message] pairs, or undefined when it passes. */
function issues(input: RequisitionFormInput, context: RequisitionFormContext = NEW_JOB) {
  return requisitionFormSchema(context)
    .safeParse(input)
    .error?.issues.map((issue) => [issue.path.join("."), issue.message]);
}

describe("a new job's checks", () => {
  it("names every missing field", () => {
    expect(issues(emptyRequisitionForm(null))).toEqual([
      ["title", "Name the job in at least 3 characters."],
      ["department_id", "Choose a department."],
      ["location_id", "Choose an office."],
      ["description_md", "Describe the job."],
      ["hiring_manager", "Choose the hiring manager."],
    ]);
    expect(issues({ ...filled, hiring_manager: null })).toEqual([["hiring_manager", "Choose the hiring manager."]]);
  });

  it("passes a filled form and sends it trimmed, with the openings as a number", () => {
    const values = requisitionFormSchema(NEW_JOB).parse(filled);
    expect(toRequisitionFields(values)).toEqual({
      title: "Senior Backend Engineer",
      department_id: "dept-engineering",
      location_id: "loc-bengaluru",
      employment_type: "full_time",
      grade_from: "L4",
      grade_to: "L5",
      openings: 2,
      hiring_manager_id: "emp-arjun-mehta",
      description_md: "Build and run the services behind payroll and hiring.",
    });
  });

  it("keeps the API's limits on the title and the description", () => {
    expect(issues({ ...filled, title: "x".repeat(121) })).toEqual([["title", "Keep the title to 120 characters or fewer."]]);
    expect(issues({ ...filled, description_md: "x".repeat(20_001) })).toEqual([["description_md", "Keep the description to 20,000 characters or fewer."]]);
  });

  it("takes 1 to 50 openings, as a whole number", () => {
    for (const openings of ["", "0", "51", "2.5", "two"]) {
      expect(issues({ ...filled, openings }), openings).toEqual([["openings", "Enter a whole number from 1 to 50."]]);
    }
    expect(issues({ ...filled, openings: "50" })).toBeUndefined();
  });

  it("keeps enough openings for the people already hired", () => {
    expect(issues({ ...filled, openings: "1" }, { grades: LADDER, hired: 2 })).toEqual([
      ["openings", "This job has hired 2 already, so it needs at least 2 openings."],
    ]);
  });
});

describe("the grade band", () => {
  it("has both ends or neither", () => {
    expect(issues({ ...filled, grade_from: "", grade_to: "" })).toBeUndefined();
    expect(issues({ ...filled, grade_from: "" })).toEqual([["grade_from", "Give the lowest grade too, or leave both empty."]]);
    expect(issues({ ...filled, grade_to: "" })).toEqual([["grade_to", "Give the highest grade too, or leave both empty."]]);
  });

  it("takes only the ladder's grades while it has any, lowest first", () => {
    expect(issues({ ...filled, grade_to: "L9" })).toEqual([["grade_to", "Choose a grade from the ladder."]]);
    expect(issues({ ...filled, grade_from: "L5", grade_to: "L3" })).toEqual([["grade_to", "The highest grade must rank at or above the lowest."]]);
    expect(issues({ ...filled, grade_from: "L4", grade_to: "L4" })).toBeUndefined();
  });

  it("keeps a band set before the ladder existed, so other edits still save", () => {
    const kept = { grades: LADDER, hired: 0, kept: { gradeFrom: "Senior", gradeTo: "Staff" } };
    expect(issues({ ...filled, grade_from: "Senior", grade_to: "Staff" }, kept)).toBeUndefined();
    expect(issues({ ...filled, grade_from: "Senior", grade_to: "Principal" }, kept)).toEqual([["grade_to", "Choose a grade from the ladder."]]);
  });

  it("takes any short label when there is no ladder", () => {
    const noLadder = { grades: [], hired: 0 };
    expect(issues({ ...filled, grade_from: "Senior", grade_to: "Staff" }, noLadder)).toBeUndefined();
    expect(issues({ ...filled, grade_from: "x".repeat(21), grade_to: "Staff" }, noLadder)).toEqual([["grade_from", "Keep a grade to 20 characters or fewer."]]);
  });
});

describe("editing a job", () => {
  const requisition = toRequisitionView(requisitionSource({ description_md: "Build and run the services behind payroll and hiring.\n" }));
  const context = { grades: LADDER, hired: requisition.hired, kept: { gradeFrom: requisition.gradeFrom, gradeTo: requisition.gradeTo } };
  const parse = (input: Partial<RequisitionFormInput>) => requisitionFormSchema(context).parse({ ...requisitionFormFor(requisition), ...input });

  it("sends nothing when nothing changed", () => {
    expect(requisitionChanges(requisition, parse({}))).toEqual({});
  });

  it("sends only the changed fields, and a cleared band as nulls", () => {
    expect(requisitionChanges(requisition, parse({ title: "Lead Backend Engineer", openings: "3" }))).toEqual({ title: "Lead Backend Engineer", openings: 3 });
    expect(requisitionChanges(requisition, parse({ grade_from: "", grade_to: "" }))).toEqual({ grade_from: null, grade_to: null });
    expect(requisitionChanges(requisition, parse({ hiring_manager: MEERA }))).toEqual({ hiring_manager_id: "emp-meera-iyer" });
  });

  it("places the API's field errors on the form's fields", () => {
    expect(requisitionFieldFor("hiring_manager_id")).toBe("hiring_manager");
    expect(requisitionFieldFor("grade_to")).toBe("grade_to");
    expect(requisitionFieldFor("status")).toBeNull();
  });
});
