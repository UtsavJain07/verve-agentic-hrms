import { ShieldCheck } from "lucide-react";

import type { Employee, EmployeePrivate } from "@/lib/api/types";
import { formatDate } from "@/lib/people/dates";
import { firstNameOf } from "@/lib/people/names";
import { load, type PageApi } from "@/lib/server/page-api";
import type { Viewer } from "@/lib/session/viewer";

import { EditPrivate } from "./edit-private";
import { FactList, NotGiven, ProfileCard } from "./fact-list";

function Address({ address }: { address: NonNullable<EmployeePrivate["address"]> }) {
  return (
    <address className="not-italic">
      {address.line1}
      {address.line2 && (
        <>
          <br />
          {address.line2}
        </>
      )}
      <br />
      {address.city}, {address.state} {address.postal_code}
      <br />
      {address.country}
    </address>
  );
}

/**
 * The private record: contact details, emergency contact and masked bank
 * details. The API shows it only to the person, their managers, HR and
 * admins; people may change their own phone, address and emergency contact.
 */
export async function PrivatePanel({ employee, viewer, api }: { employee: Employee; viewer: Viewer | null; api: PageApi }) {
  const firstName = firstNameOf(employee.name, employee.preferred_name);
  const result = await load(api.GET("/people/{employee_id}/private", { params: { path: { employee_id: employee.id } } }));
  if (!result.ok) {
    const refused = result.problem.status === 403;
    return (
      <ProfileCard title="Private details">
        <p className="flex items-start gap-2.5 text-md text-fg-muted">
          <ShieldCheck aria-hidden className="mt-0.5 size-4 shrink-0" />
          {refused
            ? `${firstName}'s private details are for ${firstName}, their managers, HR and admins.`
            : (result.problem.detail ?? result.problem.title)}
        </p>
      </ProfileCard>
    );
  }
  const record = result.data;
  const isSelf = viewer?.employee?.id === employee.id;

  return (
    <div className="grid gap-grout lg:grid-cols-2">
      <ProfileCard title="Contact" action={isSelf ? <EditPrivate record={record} /> : undefined}>
        <FactList
          facts={[
            { term: "Phone", detail: record.phone ?? <NotGiven /> },
            { term: "Personal email", detail: record.personal_email ?? <NotGiven /> },
            { term: "Date of birth", detail: record.dob ? formatDate(record.dob) : <NotGiven /> },
            { term: "Address", detail: record.address ? <Address address={record.address} /> : <NotGiven /> },
          ]}
        />
      </ProfileCard>
      <div className="flex flex-col gap-grout">
        <ProfileCard title="Emergency contact">
          {record.emergency ? (
            <FactList
              facts={[
                { term: "Name", detail: record.emergency.name },
                { term: "Relationship", detail: record.emergency.relationship },
                { term: "Phone", detail: record.emergency.phone },
              ]}
            />
          ) : (
            <NotGiven>{isSelf ? "You have not added an emergency contact yet." : "No emergency contact given."}</NotGiven>
          )}
        </ProfileCard>
        <ProfileCard title="Bank and tax">
          <FactList
            facts={[
              { term: "Bank account", detail: record.bank_masked ? <span className="font-mono">{record.bank_masked}</span> : <NotGiven /> },
              { term: "PAN", detail: record.pan_masked ? <span className="font-mono">{record.pan_masked}</span> : <NotGiven /> },
            ]}
          />
          <p className="text-sm text-fg-muted">Only the last four characters are ever shown.</p>
        </ProfileCard>
      </div>
    </div>
  );
}
