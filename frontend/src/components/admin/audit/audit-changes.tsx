import type { FieldChange } from "@/lib/audit/format";
import { cn } from "@/lib/utils";

function Value({ text }: { text: string | null }) {
  if (text === null || text === "empty") {
    return <span className="text-fg-muted italic">{text === null ? "not recorded" : "empty"}</span>;
  }
  return <span className="font-mono text-[0.8125rem] break-all text-fg">{text}</span>;
}

/**
 * What one event changed, as a small table: each field with its value before
 * and after. Events that created something have no "before", so they show a
 * single value column.
 */
export function AuditChanges({ changes, caption }: { changes: FieldChange[]; caption: string }) {
  const hasBefore = changes.some((change) => change.before !== null);
  const cell = "border-t border-grout px-3 py-2 text-left align-top";
  return (
    <table className="w-full border-separate border-spacing-0 text-sm">
      <caption className="sr-only">{caption}</caption>
      <thead>
        <tr className="text-xs text-fg-muted">
          <th scope="col" className="w-48 px-3 pb-1.5 text-left font-medium">
            Field
          </th>
          {hasBefore && (
            <th scope="col" className="px-3 pb-1.5 text-left font-medium">
              Before
            </th>
          )}
          <th scope="col" className="px-3 pb-1.5 text-left font-medium">
            {hasBefore ? "After" : "Value"}
          </th>
        </tr>
      </thead>
      <tbody>
        {changes.map((change) => (
          <tr key={change.field}>
            <th scope="row" className={cn(cell, "font-normal text-fg-muted")}>
              {change.label}
            </th>
            {hasBefore && (
              <td className={cell}>
                <Value text={change.before} />
              </td>
            )}
            <td className={cell}>
              <Value text={change.after} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
