import type { Approval, ApprovalDetail, EmployeeCard, ImpactBrief } from "@/lib/api/types";

/** A person as the API's cards describe them; synthetic, like everyone in the demo. */
export function person(name: string, overrides: Partial<EmployeeCard> = {}): EmployeeCard {
  const slug = name.toLowerCase().replace(/\s+/g, ".");
  return {
    id: `emp-${slug}`,
    code: "VRV-0001",
    name,
    preferred_name: null,
    title: "Software Engineer",
    grade: "L2",
    department: { id: "dept-eng", name: "Engineering", hue: 4 },
    location: { id: "loc-blr", name: "Bengaluru", city: "Bengaluru" },
    manager: null,
    status: "active",
    join_date: "2024-04-01",
    tile_color: "#c8643c",
    skills: [],
    work_email: `${slug}@example.com`,
    ...overrides,
  } as EmployeeCard;
}

/** A pending leave approval, due in two days unless overridden. */
export function leaveApproval(id: string, requester: string, overrides: Partial<Approval> = {}): Approval {
  return {
    id,
    subject_type: "leave_request",
    subject_id: `leave-${id}`,
    kind: "business",
    requested_by: person(requester),
    approver_rule: "manager",
    approver: person("Arjun Mehta"),
    status: "pending",
    decision_note: null,
    decided_by: null,
    decided_at: null,
    due_at: "2026-12-12T04:30:00Z",
    created_at: "2026-12-10T04:30:00Z",
    version: 1,
    leave: {
      code: "LR-0001",
      leave_type_code: "CL",
      leave_type_name: "Casual leave",
      start_date: "2026-12-14",
      end_date: "2026-12-15",
      start_half: "first",
      end_half: "second",
      days: "2.00",
      reason: "Family visit",
    },
    regularisation: null,
    ...overrides,
  } as Approval;
}

/** A job opening waiting for HR, submitted by its hiring manager; it carries no pay. */
export function requisitionApproval(id: string, requester: string, overrides: Partial<Approval> = {}): Approval {
  return leaveApproval(id, requester, {
    subject_type: "requisition",
    subject_id: `req-${id}`,
    approver_rule: "hr",
    approver: null,
    leave: null,
    regularisation: null,
    requisition: {
      id: `req-${id}`,
      title: "Backend Engineer",
      department: { id: "dept-eng", name: "Engineering", hue: 4 },
      location: { id: "loc-blr", name: "Bengaluru", city: "Bengaluru" },
      employment_type: "full_time",
      openings: 2,
      grade_from: "L2",
      grade_to: "L3",
      hiring_manager_name: requester,
    },
    ...overrides,
  });
}

export const IMPACT: ImpactBrief = {
  team_size: 5,
  team_out: [],
  days: [
    { date: "2026-12-14", out: 1, present: 4, coverage: 80 },
    { date: "2026-12-15", out: 2, present: 3, coverage: 60 },
  ],
  coverage: 60,
  balance_before: "8.00",
  pending_days: "2.00",
  balance_after: "6.00",
  flags: [],
};

export function withImpact(approval: Approval, impact: ImpactBrief = IMPACT): ApprovalDetail {
  return { ...approval, impact } as ApprovalDetail;
}
