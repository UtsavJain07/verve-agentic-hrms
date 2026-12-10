import { PersonLink } from "@/components/people/person-link";
import { Badge } from "@/components/ui/badge";
import type { Employee } from "@/lib/api/types";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";
import { firstNameOf } from "@/lib/people/names";
import { load, type PageApi } from "@/lib/server/page-api";

import { FactList, NotGiven, ProfileCard } from "./fact-list";

/** The overview: the basics, skills, and the people who report to them. */
export async function OverviewPanel({ employee, api }: { employee: Employee; api: PageApi }) {
  const firstName = firstNameOf(employee.name, employee.preferred_name);
  const reports =
    employee.direct_reports_count > 0
      ? await load(api.GET("/people", { params: { query: { manager_id: employee.id, sort: "name", limit: 100 } } }))
      : null;

  return (
    <div className="grid gap-grout lg:grid-cols-5">
      <ProfileCard title="About" className="lg:col-span-3">
        <FactList
          facts={[
            { term: "Office", detail: `${employee.location.name}, ${employee.location.city}` },
            { term: "Employment", detail: EMPLOYMENT_TYPE_LABELS[employee.employment_type] },
            {
              term: "Preferred name",
              detail: employee.preferred_name ?? <NotGiven>Goes by {firstName}</NotGiven>,
            },
            {
              term: "Direct reports",
              detail: employee.direct_reports_count === 0 ? <NotGiven>None</NotGiven> : employee.direct_reports_count,
            },
          ]}
        />
        <div className="flex flex-col gap-2">
          <h4 className="text-sm text-fg-muted">Skills</h4>
          {employee.skills.length === 0 ? (
            <NotGiven>No skills listed yet.</NotGiven>
          ) : (
            <ul className="flex flex-wrap gap-2">
              {employee.skills.map((skill) => (
                <li key={skill}>
                  <Badge>{skill}</Badge>
                </li>
              ))}
            </ul>
          )}
        </div>
      </ProfileCard>

      <ProfileCard title={employee.direct_reports_count > 0 ? `${firstName}'s team` : "Team"} className="lg:col-span-2">
        {reports === null && <NotGiven>No one reports to {firstName}.</NotGiven>}
        {reports !== null && !reports.ok && <NotGiven>The team could not be loaded. {reports.problem.detail}</NotGiven>}
        {reports?.ok && (
          <ul className="flex flex-col gap-3">
            {reports.data.items.map((report) => (
              <li key={report.id} className="relative">
                <PersonLink person={report} detail={report.title} stretch />
              </li>
            ))}
          </ul>
        )}
      </ProfileCard>
    </div>
  );
}
