import { PageProblem } from "@/components/feedback/page-problem";
import { Skeleton } from "@/components/ui/skeleton";
import { Tile } from "@/components/verve/tile";
import { formatDate } from "@/lib/people/dates";
import { load, pageApi } from "@/lib/server/page-api";

import { ResultChart } from "./result-chart";

/**
 * The prebuilt dashboards, rendered on the server per request as SVG: the
 * browser gets finished charts and no code for them. Each runs as the viewer,
 * so a manager's numbers cover their team, and payroll cost is there for HR
 * alone (the API leaves it out for everyone else).
 */
export async function Dashboards() {
  const api = await pageApi();
  const result = await load(api.GET("/analytics/dashboards"));
  if (!result.ok) {
    return <PageProblem problem={result.problem} />;
  }
  const { as_of: asOf, tiles } = result.data;

  return (
    <section aria-labelledby="dashboards-heading" data-testid="analytics-dashboards" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="dashboards-heading" className="text-xl text-fg">
          Dashboards
        </h2>
        <p className="text-sm text-fg-muted">As of {formatDate(asOf)}</p>
      </div>
      <ul className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
        {tiles.map((tile, index) => (
          <li key={tile.name} data-testid="dashboard-tile" data-dashboard={tile.name} className="enter-tile min-w-0" style={{ "--stagger": index }}>
            <Tile tilt={false} className="h-full">
              <ResultChart id={`dashboard-${tile.name}`} title={tile.title} chart={tile.chart} result={tile.result} problem={tile.problem} headingLevel={3} />
            </Tile>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The dashboards as outlines of the same size while the server runs them. */
export function DashboardsSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-4">
      <span className="sr-only">Loading the dashboards</span>
      <Skeleton className="h-7 w-36" />
      <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} className="h-80 rounded-card" />
        ))}
      </div>
    </div>
  );
}
