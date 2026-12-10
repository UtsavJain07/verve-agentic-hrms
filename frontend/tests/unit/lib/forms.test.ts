import { describe, expect, it, vi } from "vitest";

import { hireFieldFor, hireFormSchema, emptyHireForm, toEmployeeCreate } from "@/components/people/add-employee/hire-schema";
import { changedFields, editEmployeeSchema, editFieldFor, formForEmployee } from "@/components/profile/edit-employee-schema";
import { editPrivateSchema, formForPrivate, privateChanges, privateFieldFor } from "@/components/profile/edit-private-schema";
import { sortFieldProblems } from "@/lib/forms/problem-fields";
import { explainSaveFailure, isStale } from "@/lib/forms/save-failure";
import { ProblemError, type Problem } from "@/lib/problem";

import { employee, fakeId, privateRecord } from "../../support/people";

const redirect = vi.hoisted(() => ({ toSignIn: vi.fn() }));
vi.mock("@/lib/auth/sign-in-redirect", () => ({ redirectToSignIn: redirect.toSignIn }));

function problem(overrides: Partial<Problem>): ProblemError {
  return new ProblemError({ type: "urn:verve:problem:validation-failed", title: "Validation failed", status: 422, ...overrides });
}

describe("sortFieldProblems", () => {
  it("puts each message on the field it is about, once, and keeps the rest", () => {
    const sorted = sortFieldProblems(
      {
        type: "urn:verve:problem:validation-failed",
        title: "Validation failed",
        status: 422,
        errors: [
          { pointer: "/body/work_email", detail: "Not an email." },
          { pointer: "/body/work_email", detail: "Too long." },
          { pointer: "/body/skills/3", detail: "Too long." },
          { pointer: "/body/address/city", detail: "Required." },
          { pointer: "/query/limit", detail: "Too big." },
        ],
      },
      (field, deeper) => (field === "address" ? (`address.${deeper[0]}` as const) : field === "work_email" ? "work_email" : null),
    );
    expect(sorted.byField).toEqual([
      { field: "work_email", message: "Not an email." },
      { field: "address.city", message: "Required." },
    ]);
    expect(sorted.other).toEqual(["Too long.", "Too big."]);
  });
});

describe("explainSaveFailure", () => {
  const options = () => ({ fieldFor: editFieldFor, showOnField: vi.fn() });

  it("shows field problems on their fields, focusing the first", () => {
    const opts = options();
    const alert = explainSaveFailure(
      problem({ errors: [{ pointer: "/body/title", detail: "Too long." }, { pointer: "/body/grade", detail: "Required." }] }),
      opts,
    );
    expect(alert).toBeNull();
    expect(opts.showOnField.mock.calls).toEqual([
      ["title", "Too long.", true],
      ["grade", "Required.", false],
    ]);
  });

  it("puts a clash with another record on its field", () => {
    const opts = { ...options(), conflict: { field: "work_email" as const, message: "Taken." } };
    expect(explainSaveFailure(problem({ status: 409, title: "Conflict" }), opts)).toBeNull();
    expect(opts.showOnField).toHaveBeenCalledWith("work_email", "Taken.", true);
  });

  it("explains a stale version, a reused key, an unknown failure and an ended session", () => {
    expect(explainSaveFailure(problem({ status: 412, title: "Precondition failed" }), options())?.title).toBe("Someone else saved first");
    expect(explainSaveFailure(problem({ status: 428, title: "Precondition required" }), options())?.title).toBe("Someone else saved first");
    expect(
      explainSaveFailure(problem({ status: 422, type: "urn:verve:problem:idempotency-key-reuse", title: "Key reused" }), options())?.title,
    ).toBe("This may already be saved");
    expect(explainSaveFailure(new Error("boom"), options())?.title).toBe("Nothing was saved");
    expect(explainSaveFailure(problem({ status: 403, title: "Forbidden", detail: "Not yours." }), options())).toEqual({
      title: "Forbidden",
      detail: "Not yours.",
    });
    explainSaveFailure(problem({ status: 401, title: "Unauthorized" }), options());
    expect(redirect.toSignIn).toHaveBeenCalledTimes(1);
  });

  it("knows which failures mean the record changed underneath the form", () => {
    expect(isStale(problem({ status: 412 }))).toBe(true);
    expect(isStale(problem({ status: 428 }))).toBe(true);
    expect(isStale(problem({ status: 409 }))).toBe(false);
    expect(isStale(new Error("x"))).toBe(false);
  });
});

describe("the Add employee form", () => {
  const valid = {
    ...emptyHireForm("2026-12-14"),
    first_name: "  Ishita ",
    last_name: "Verma",
    work_email: "ishita.verma@example.com",
    title: "Data Analyst",
    grade: "L3",
    department_id: fakeId(9001),
    location_id: fakeId(9101),
    manager: { id: fakeId(2), name: "Arjun Mehta", code: "EMP-1010", title: "Engineering Manager", tile_color: "#9b7bea" },
    skills: "SQL, python, sql",
  };

  it("turns a checked form into the API's request body", () => {
    const values = hireFormSchema.parse(valid);
    expect(toEmployeeCreate(values)).toEqual({
      first_name: "Ishita",
      last_name: "Verma",
      preferred_name: null,
      work_email: "ishita.verma@example.com",
      title: "Data Analyst",
      grade: "L3",
      department_id: fakeId(9001),
      location_id: fakeId(9101),
      manager_id: fakeId(2),
      employment_type: "full_time",
      join_date: "2026-12-14",
      skills: ["SQL", "python"],
      create_user: true,
      role: "employee",
    });
  });

  it("gives no role to someone without a sign-in", () => {
    const values = hireFormSchema.parse({ ...valid, create_user: false, role: "hr" });
    expect(toEmployeeCreate(values).role).toBe("employee");
  });

  it("refuses what the API would refuse", () => {
    const result = hireFormSchema.safeParse({ ...valid, first_name: " ", work_email: "ishita@", department_id: "" });
    expect(result.success).toBe(false);
    const fields = result.error?.issues.map((issue) => issue.path.join("."));
    expect(fields).toEqual(["first_name", "work_email", "department_id"]);
  });

  it("maps the API's field names onto the form's", () => {
    expect(hireFieldFor("manager_id")).toBe("manager");
    expect(hireFieldFor("work_email")).toBe("work_email");
    expect(hireFieldFor("salary")).toBeNull();
  });
});

describe("the Edit details form", () => {
  const record = employee({ preferred_name: null, title: "Software Engineer", grade: "L3", skills: ["React", "SQL"] });

  it("sends only what changed", () => {
    const unchanged = editEmployeeSchema.parse(formForEmployee(record));
    expect(changedFields(record, unchanged)).toEqual({});
    const edited = editEmployeeSchema.parse({ ...formForEmployee(record), preferred_name: " Ash ", skills: "React, SQL, Go", title: "Senior Engineer" });
    expect(changedFields(record, edited)).toEqual({ preferred_name: "Ash", title: "Senior Engineer", skills: ["React", "SQL", "Go"] });
  });

  it("clears a preferred name with null", () => {
    const named = employee({ preferred_name: "Ash" });
    const values = editEmployeeSchema.parse({ ...formForEmployee(named), preferred_name: "" });
    expect(changedFields(named, values)).toEqual({ preferred_name: null });
  });
});

describe("the private details form", () => {
  const record = privateRecord();

  it("sends only the parts that changed", () => {
    const same = editPrivateSchema.parse(formForPrivate(record));
    expect(privateChanges(record, same)).toEqual({});
    const moved = editPrivateSchema.parse({ ...formForPrivate(record), address: { ...formForPrivate(record).address, city: "Mysuru" } });
    expect(privateChanges(record, moved)).toEqual({ address: { ...record.address, city: "Mysuru", line2: null } });
  });

  it("removes a part when every field of it is emptied", () => {
    const form = formForPrivate(record);
    const values = editPrivateSchema.parse({ ...form, phone: "", emergency: { name: "", relationship: "", phone: "" } });
    expect(privateChanges(record, values)).toEqual({ phone: null, emergency: null });
  });

  it("asks for a whole part when only some of it is filled in", () => {
    const form = formForPrivate(privateRecord({ address: null, emergency: null }));
    const result = editPrivateSchema.safeParse({ ...form, address: { ...form.address, city: "Pune" }, emergency: { ...form.emergency, phone: "12" } });
    expect(result.success).toBe(false);
    const fields = result.error?.issues.map((issue) => issue.path.join("."));
    expect(fields).toEqual(
      expect.arrayContaining(["address.line1", "address.state", "address.postal_code", "address.country", "emergency.name", "emergency.phone"]),
    );
    expect(fields).not.toContain("address.line2");
  });

  it("maps nested API pointers onto the exact field", () => {
    expect(privateFieldFor("address", ["postal_code"])).toBe("address.postal_code");
    expect(privateFieldFor("address", [])).toBe("address.line1");
    expect(privateFieldFor("emergency", ["phone"])).toBe("emergency.phone");
    expect(privateFieldFor("phone", [])).toBe("phone");
    expect(privateFieldFor("dob", [])).toBeNull();
  });
});
