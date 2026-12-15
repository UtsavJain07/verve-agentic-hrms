import type { CopilotPageContext } from "@/lib/api/types";

export type PageContext = CopilotPageContext;

/*
 * Where the asker is when they ask, sent with every message so that "this
 * person" or "these days" can mean what the page shows. The page is the path
 * without its ids; on a page about one record, the record's kind and id come
 * along. Nothing else of the page is sent.
 */

/** Pages about one record: the path before the id, and what kind of record the id names. */
const ENTITY_PAGES: ReadonlyArray<{ prefix: string; entityType: string }> = [
  { prefix: "/app/people", entityType: "employee" },
  { prefix: "/app/knowledge", entityType: "document" },
  { prefix: "/app/onboarding", entityType: "onboarding" },
  { prefix: "/app/payroll/runs", entityType: "payroll_run" },
  { prefix: "/app/payslips", entityType: "payslip" },
  { prefix: "/app/recruiting/interviews", entityType: "interview" },
  { prefix: "/app/recruiting/jobs", entityType: "requisition" },
  { prefix: "/app/vera/runs", entityType: "agent_run" },
];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** The API's rule for a page: /app and at most three lower-case segments of letters, digits and dashes. */
const PAGE = /^\/app(\/[a-z0-9-]+){0,3}$/;
const MAX_SEGMENTS = 3;

/** The path's segments after /app, without empty ones; null when the path is not an app page. */
function segmentsOf(pathname: string): string[] | null {
  const path = pathname.split(/[?#]/)[0] ?? "";
  const segments = path.split("/").filter(Boolean);
  return segments[0] === "app" ? segments.slice(1) : null;
}

/** The context of the page at `pathname`; plain "/app" for anything that is not an app page. */
export function pageContextFor(pathname: string): PageContext {
  const segments = segmentsOf(pathname);
  if (segments === null) {
    return { page: "/app" };
  }
  const idAt = segments.findIndex((segment) => UUID.test(segment));
  const named = (idAt === -1 ? segments : segments.slice(0, idAt)).map((segment) => segment.toLowerCase());
  const kept: string[] = [];
  for (const segment of named.slice(0, MAX_SEGMENTS)) {
    if (!/^[a-z0-9-]+$/.test(segment)) {
      break;
    }
    kept.push(segment);
  }
  const page = ["/app", ...kept].join("/");
  if (!PAGE.test(page)) {
    return { page: "/app" };
  }
  const entityId = idAt === -1 ? undefined : segments[idAt]?.toLowerCase();
  const entity = entityId === undefined ? undefined : ENTITY_PAGES.find((candidate) => candidate.prefix === page);
  return entity && entityId ? { page, entity_type: entity.entityType, entity_id: entityId } : { page };
}
