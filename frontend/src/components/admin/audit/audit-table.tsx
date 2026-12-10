import type { AuditEvent } from "@/lib/api/types";

import { AuditRow } from "./audit-row";

const HEAD = "h-11 border-b border-grout-strong px-3 text-left text-sm font-medium text-fg-muted";

/**
 * The events as a table, newest first. Wide screens see every column; narrow
 * ones scroll it sideways rather than hiding columns, because in an audit
 * trail every column matters.
 */
export function AuditTable({ events }: { events: AuditEvent[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[60rem] border-separate border-spacing-0 text-md">
        <caption className="sr-only">Audit events, newest first</caption>
        <thead>
          <tr>
            <th scope="col" className={HEAD}>
              When
            </th>
            <th scope="col" className={HEAD}>
              Who
            </th>
            <th scope="col" className={HEAD}>
              From
            </th>
            <th scope="col" className={HEAD}>
              Action
            </th>
            <th scope="col" className={HEAD}>
              About
            </th>
            <th scope="col" className={HEAD}>
              <span className="sr-only">What changed</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {events.map((event) => (
            <AuditRow key={event.seq} event={event} />
          ))}
        </tbody>
      </table>
    </div>
  );
}
