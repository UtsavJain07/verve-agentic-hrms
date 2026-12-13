import { Briefcase } from "lucide-react";

import { gradeRangeText, type RequisitionSubjectView } from "@/lib/approvals/subjects";
import { EMPLOYMENT_TYPE_LABELS } from "@/lib/people/labels";

/**
 * What a job opening is about: where the role sits, how many people it
 * hires, at which grades and for whom, and what approving does. It carries
 * no pay: that is decided in each offer. The requester is on the card
 * around it.
 */
export function RequisitionBrief({ subject }: { subject: RequisitionSubjectView }) {
  const rows: [string, string][] = [
    ["Department", subject.department],
    ["Office", subject.office],
    ["Employment", EMPLOYMENT_TYPE_LABELS[subject.employmentType]],
    ["Openings", String(subject.openings)],
    ["Grade", gradeRangeText(subject.gradeFrom, subject.gradeTo) ?? "Not set"],
    ["Hiring manager", subject.hiringManager],
  ];
  return (
    <section
      aria-labelledby="requisition-brief-heading"
      className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-2/60 p-4"
      data-testid="requisition-brief"
    >
      <h3 id="requisition-brief-heading" className="text-base font-medium text-fg">
        Job opening
      </h3>
      <dl className="grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
        {rows.map(([term, value]) => (
          <div key={term} className="flex min-w-0 flex-col gap-0.5">
            <dt className="text-sm text-fg-muted">{term}</dt>
            <dd className="text-md break-words text-fg">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="flex items-start gap-2 text-sm text-fg-muted">
        <Briefcase aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        Approving opens the job: it goes on the careers page and takes applications. Rejecting returns it to draft, with your note.
      </p>
    </section>
  );
}
