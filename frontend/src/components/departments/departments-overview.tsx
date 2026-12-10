import Link from "next/link";

import { PageProblem } from "@/components/feedback/page-problem";
import { Button } from "@/components/ui/button";
import { load, pageApi } from "@/lib/server/page-api";

import { DepartmentCard } from "./department-card";

/**
 * Every department with its headcount and head, largest first, rendered on
 * the server per request. One API call; no code for it reaches the browser
 * except the count roll-up and the tiles' hover tilt.
 */
export async function DepartmentsOverview() {
  const api = await pageApi();
  const result = await load(api.GET("/departments"));
  if (!result.ok) {
    return <PageProblem problem={result.problem} />;
  }
  const departments = [...result.data].sort((first, second) => second.headcount - first.headcount || first.name.localeCompare(second.name));
  if (departments.length === 0) {
    return (
      <section className="glaze flex flex-col items-start gap-4 rounded-card border border-grout p-8">
        <h2 className="text-2xl text-fg">No departments yet</h2>
        <p className="max-w-prose text-md text-fg-muted">Departments appear here once they are set up.</p>
        <Button asChild variant="secondary">
          <Link href="/app">Back to the Command Center</Link>
        </Button>
      </section>
    );
  }
  const total = departments.reduce((sum, department) => sum + department.headcount, 0);
  const byId = new Map(departments.map((department) => [department.id, department]));
  const led = departments.filter((department) => department.head && department.head.status !== "exited").length;

  return (
    <div className="flex flex-col gap-6">
      <p className="enter-rise -mt-4 text-lg text-fg-muted" style={{ "--stagger": 1 }}>
        <span className="text-fg tabular-nums">{total}</span> people in <span className="text-fg tabular-nums">{departments.length}</span>{" "}
        departments; <span className="text-fg tabular-nums">{led}</span> of them have a named head.
      </p>
      <ul aria-label="Departments" className="grid gap-grout sm:grid-cols-2 xl:grid-cols-3">
        {departments.map((department, index) => (
          <li key={department.id} className="enter-tile" style={{ "--stagger": Math.min(index, 11) }}>
            <DepartmentCard department={department} parent={department.parent_id ? (byId.get(department.parent_id) ?? null) : null} total={total} />
          </li>
        ))}
      </ul>
    </div>
  );
}
