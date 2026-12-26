import type { AnalyticsAnswer, AnalyticsCatalogue, AnalyticsPin, DashboardTile } from "@/lib/analytics/answers";
import type { Permission, Role } from "@/lib/api/types";
import type { ChartData } from "@/lib/charts/spec";
import type { Viewer } from "@/lib/session/viewer";

import { attritionBar, headcountLine, leaveStacked, payrollArea } from "../charts/fixtures";

/*
 * Analytics answers, pins and dashboards as the API sends them, for the
 * page's tests. People are made up; numbers are the chart fixtures'.
 */

/** An openapi-fetch result: the data, or the problem with its status. */
export function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** A problem of the kind `slug`, with the API's own detail when given. */
export function problem(slug: string, status: number, detail?: string) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status, detail }, status);
}

const ANALYTICS: Permission[] = ["directory.read", "analytics.query"];

/** A viewer of `role`; employees cannot use Analytics. */
export function viewerAs(role: Role): Viewer {
  return {
    userId: `user-${role}`,
    email: `${role}.person@example.com`,
    role,
    permissions: role === "employee" ? ["directory.read"] : ANALYTICS,
    employee: { id: `emp-${role}`, code: "VRV-0100", name: "Sam Rivera", title: "People Partner", tileColor: "#3d5bd9" },
  };
}

export const SQL = [
  "SELECT department, sum(leavers) AS leavers",
  "FROM analytics.attrition_monthly",
  "WHERE month >= DATE '2026-04-01' AND month < DATE '2026-10-01'",
  "GROUP BY department ORDER BY department LIMIT 200",
].join(" ");

export const QUESTION = "Attrition by department, last two quarters";

/** An answered question drawn as `chart`. */
export function analyticsAnswer(overrides: Partial<AnalyticsAnswer> = {}, chart: ChartData = attritionBar): AnalyticsAnswer {
  return {
    id: "q-0001",
    question: QUESTION,
    status: "answered",
    sql: SQL,
    explanation: "Leavers per department from April to September 2026: one in Engineering and one in Finance.",
    chart: chart.spec,
    columns: [...chart.columns],
    rows: chart.rows.map((row) => [...row]),
    row_count: chart.rows.length,
    attempts: 1,
    flags: [],
    ...overrides,
  };
}

export const CATALOGUE: AnalyticsCatalogue = {
  views: [
    {
      name: "headcount_monthly",
      description: "Headcount at each month's end.",
      grain: "month, department, location",
      columns: [],
      example_questions: ["Headcount by department", "Joiners by month this year"],
    },
    {
      name: "attrition_monthly",
      description: "Leavers and the attrition rate by month.",
      grain: "month, department",
      columns: [],
      example_questions: [QUESTION, "headcount by department"],
    },
  ],
};

/** A dashboard tile with rows, or with a problem instead. */
export function tile(name: DashboardTile["name"], chart: ChartData, problemText: string | null = null): DashboardTile {
  return {
    name,
    title: chart.spec.title,
    sql: SQL,
    chart: chart.spec,
    result: problemText === null ? { columns: [...chart.columns], rows: chart.rows.map((row) => [...row]), row_count: chart.rows.length } : null,
    problem: problemText,
  };
}

export const TILES: DashboardTile[] = [
  tile("headcount", headcountLine),
  tile("attrition", attritionBar),
  tile("leave_utilisation", leaveStacked),
  tile("payroll_cost", payrollArea),
];

/** A pin of the attrition answer, run again with the same rows, or with a problem. */
export function pin(id: string, problemText: string | null = null): AnalyticsPin {
  return {
    id,
    question: QUESTION,
    title: attritionBar.spec.title,
    sql: SQL,
    chart: attritionBar.spec,
    query_id: "q-0001",
    created_at: "2026-12-14T09:30:00Z",
    result: problemText === null ? { columns: [...attritionBar.columns], rows: attritionBar.rows.map((row) => [...row]), row_count: 2 } : null,
    problem: problemText,
  };
}
