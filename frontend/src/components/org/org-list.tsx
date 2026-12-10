import Link from "next/link";

import type { OrgNode } from "@/lib/api/types";

/** One person and, nested under them, everyone who reports to them. */
function Branch({ node }: { node: OrgNode }) {
  const { employee } = node;
  return (
    <li>
      <Link href={`/app/people/${employee.id}`} className="text-fg hover:underline">
        {employee.name}
      </Link>
      <span className="text-fg-muted">
        , {employee.title}, {employee.department.name}
      </span>
      {node.children.length > 0 && (
        <ul className="mt-1 flex flex-col gap-1 border-l border-grout pl-4">
          {node.children.map((child) => (
            <Branch key={child.employee.id} node={child} />
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * The same org chart as nested lists: readable with a screen reader or the
 * keyboard alone, and searchable with the browser's find.
 */
export function OrgList({ root }: { root: OrgNode }) {
  return (
    <details className="group rounded-card border border-grout bg-surface-1 px-5 py-4">
      <summary className="cursor-pointer text-md text-fg-muted marker:text-fg-muted hover:text-fg">
        Read the org chart as a list
      </summary>
      <ul className="mt-4 flex flex-col gap-1 text-md">
        <Branch node={root} />
      </ul>
    </details>
  );
}
