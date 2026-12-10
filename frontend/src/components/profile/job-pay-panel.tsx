import Link from "next/link";
import { Lock } from "lucide-react";

import { DepartmentChip } from "@/components/verve/department-chip";
import type { Employee } from "@/lib/api/types";
import { formatDate } from "@/lib/people/dates";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import { firstNameOf } from "@/lib/people/names";
import { load, type PageApi } from "@/lib/server/page-api";
import type { Viewer } from "@/lib/session/viewer";

import { BreakGlass } from "./break-glass";
import { CompensationHistory } from "./compensation-table";
import { FactList, NotGiven, ProfileCard } from "./fact-list";

/** Who may see this pay, as the API decides it: the person, HR, and admins only with a recorded reason. */
type PayAccess = "direct" | "break-glass" | "none";

function payAccess(employee: Employee, viewer: Viewer | null): PayAccess {
  if (viewer?.employee?.id === employee.id || viewer?.role === "hr") {
    return "direct";
  }
  return viewer?.role === "admin" ? "break-glass" : "none";
}

/** The job as it stands, and pay for those allowed to see it. */
export async function JobPayPanel({ employee, viewer, api }: { employee: Employee; viewer: Viewer | null; api: PageApi }) {
  const firstName = firstNameOf(employee.name, employee.preferred_name);
  const access = payAccess(employee, viewer);
  const pay =
    access === "direct"
      ? await load(api.GET("/people/{employee_id}/compensation", { params: { path: { employee_id: employee.id } } }))
      : null;

  return (
    <div className="grid gap-grout lg:grid-cols-2">
      <ProfileCard title="Job">
        <FactList
          facts={[
            { term: "Title", detail: employee.title },
            { term: "Grade", detail: employee.grade },
            { term: "Department", detail: <DepartmentChip name={employee.department.name} hue={employee.department.hue} /> },
            { term: "Office", detail: `${employee.location.name}, ${employee.location.city}` },
            {
              term: "Manager",
              detail: employee.manager ? (
                <Link href={`/app/people/${employee.manager.id}`} className="hover:underline">
                  {employee.manager.name}
                </Link>
              ) : (
                <NotGiven>No one</NotGiven>
              ),
            },
            { term: "Employment", detail: EMPLOYMENT_TYPE_LABELS[employee.employment_type] },
            { term: "Started", detail: formatDate(employee.join_date) },
            { term: "Last day", detail: employee.exit_date ? formatDate(employee.exit_date) : <NotGiven>Not set</NotGiven> },
          ]}
        />
      </ProfileCard>

      <ProfileCard title="Pay">
        {access === "none" && (
          <p className="flex items-start gap-2.5 text-md text-fg-muted">
            <Lock aria-hidden className="mt-0.5 size-4 shrink-0" />
            Pay is private: only {firstName} and HR can see it.
          </p>
        )}
        {access === "break-glass" && <BreakGlass employeeId={employee.id} firstName={firstName} />}
        {pay && !pay.ok && <NotGiven>Pay could not be loaded. {pay.problem.detail}</NotGiven>}
        {pay?.ok && <CompensationHistory revisions={pay.data} />}
      </ProfileCard>
    </div>
  );
}
