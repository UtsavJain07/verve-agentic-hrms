import type { Employee, EmployeeCard, EmployeePrivate, OrgNode } from "@/lib/api/types";

/* Synthetic people for the unit tests. Ids are fixed, names are invented and emails use example.com. */

let counter = 0;

/** A made-up id in UUID shape; `n` keeps it stable when a test needs to refer back to it. */
export function fakeId(n: number = ++counter): string {
  return `0193a7c2-0000-7000-8000-${n.toString(16).padStart(12, "0")}`;
}

export const ENGINEERING = { id: fakeId(9001), name: "Engineering", hue: 3 };
export const SALES = { id: fakeId(9002), name: "Sales", hue: 0 };

/** An employee card with sensible defaults; override what the test is about. */
export function card(overrides: Partial<EmployeeCard> = {}): EmployeeCard {
  const id = overrides.id ?? fakeId();
  return {
    id,
    code: "EMP-1001",
    name: "Asha Rao",
    preferred_name: null,
    title: "Software Engineer",
    grade: "L3",
    department: ENGINEERING,
    location: { id: fakeId(9101), name: "Bengaluru HQ", city: "Bengaluru" },
    manager: null,
    status: "active",
    join_date: "2024-03-04",
    tile_color: "#9b7bea",
    skills: [],
    work_email: "asha.rao@example.com",
    ...overrides,
  };
}

/** A full public record, as GET /people/{id} returns it. */
export function employee(overrides: Partial<Employee> = {}): Employee {
  return {
    ...card(overrides),
    direct_reports_count: 0,
    employment_type: "full_time",
    exit_date: null,
    version: 3,
    ...overrides,
  };
}

/** A private record with every part filled in. */
export function privateRecord(overrides: Partial<EmployeePrivate> = {}): EmployeePrivate {
  return {
    employee_id: fakeId(9201),
    personal_email: "asha.home@example.com",
    phone: "+91 98765 43210",
    dob: "1994-05-17",
    address: { line1: "12 Lake Road", line2: null, city: "Bengaluru", state: "Karnataka", postal_code: "560001", country: "India" },
    emergency: { name: "Ravi Rao", relationship: "sibling", phone: "+91 91234 56789" },
    bank_masked: "XXXXXXXX1234",
    pan_masked: "XXXXXX123F",
    version: 2,
    ...overrides,
  };
}

/** An org tree node: `person` with `children` below. */
export function node(person: EmployeeCard, children: OrgNode[] = [], hasMore = false): OrgNode {
  return { employee: person, children, has_more: hasMore };
}
