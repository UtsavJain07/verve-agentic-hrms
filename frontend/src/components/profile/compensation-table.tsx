import type { Compensation } from "@/lib/api/types";
import { formatDate } from "@/lib/people/dates";
import { formatMoney, percentChange } from "@/lib/people/money";

/** A revision's salary structure, when it names one (none means the company's default at the time of payroll). */
function structureOf(revision: Compensation): string | null {
  return revision.structure?.name ?? null;
}

/**
 * Pay history: the current annual pay as the headline, then every revision,
 * newest first, with how much it changed from the one before and the salary
 * structure that splits it into payslip lines.
 */
export function CompensationHistory({ revisions }: { revisions: Compensation[] }) {
  const [current] = revisions;
  if (!current) {
    return <p className="text-md text-fg-muted">No pay revisions are recorded yet.</p>;
  }
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col gap-1">
        <p className="text-sm text-fg-muted">Current annual pay (cost to company)</p>
        <p className="text-4xl text-fg tabular-nums">{formatMoney(current.annual_ctc, current.currency)}</p>
        <p className="text-sm text-fg-muted">Since {formatDate(current.effective_from)}</p>
      </div>
      <table className="w-full border-separate border-spacing-0 text-md">
        <caption className="sr-only">Pay revisions, newest first</caption>
        <thead>
          <tr className="text-left text-sm text-fg-muted">
            <th scope="col" className="border-b border-grout-strong py-2 pr-3 font-medium">
              From
            </th>
            <th scope="col" className="border-b border-grout-strong px-3 py-2 text-right font-medium">
              Annual pay
            </th>
            <th scope="col" className="border-b border-grout-strong px-3 py-2 text-right font-medium">
              Change
            </th>
            <th scope="col" className="border-b border-grout-strong px-3 py-2 font-medium max-sm:hidden">
              Structure
            </th>
            <th scope="col" className="border-b border-grout-strong py-2 pl-3 font-medium max-sm:hidden">
              Reason
            </th>
          </tr>
        </thead>
        <tbody>
          {revisions.map((revision, index) => {
            const previous = revisions[index + 1];
            const change = previous ? percentChange(previous.annual_ctc, revision.annual_ctc) : null;
            return (
              <tr key={revision.id}>
                <td className="border-b border-grout py-2.5 pr-3 whitespace-nowrap text-fg">{formatDate(revision.effective_from)}</td>
                <td className="border-b border-grout px-3 py-2.5 text-right text-fg tabular-nums">
                  {formatMoney(revision.annual_ctc, revision.currency)}
                </td>
                <td className="border-b border-grout px-3 py-2.5 text-right text-fg-muted tabular-nums">{change ?? "First"}</td>
                <td className="border-b border-grout px-3 py-2.5 text-fg-muted max-sm:hidden">{structureOf(revision) ?? "Company default"}</td>
                <td className="border-b border-grout py-2.5 pl-3 text-fg-muted max-sm:hidden">{revision.reason}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
