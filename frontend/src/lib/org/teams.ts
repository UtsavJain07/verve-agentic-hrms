import type { OrgNode } from "@/lib/api/types";
import type { Viewer } from "@/lib/session/viewer";

/*
 * Teams, as the team board and the team calendar offer them: a team is a
 * person with direct reports. People see their own team; HR and admins may
 * look at any team, as the API allows them to.
 */

/** Someone who leads a team, as a choice in a list. */
export interface TeamLead {
  id: string;
  name: string;
  title: string;
}

/** Everyone in the tree with direct reports, in name order. */
export function teamLeadsIn(root: OrgNode): TeamLead[] {
  const leads: TeamLead[] = [];
  const stack: OrgNode[] = [root];
  for (let node = stack.pop(); node !== undefined; node = stack.pop()) {
    // has_more: the reports exist but sit below the depth the API sent.
    if (node.children.length > 0 || node.has_more) {
      leads.push({ id: node.employee.id, name: node.employee.name, title: node.employee.title });
    }
    stack.push(...node.children);
  }
  return leads.sort((first, second) => first.name.localeCompare(second.name, "en"));
}

/** True for the roles the API lets see every team: HR and admins. */
export function seesEveryTeam(viewer: Pick<Viewer, "role">): boolean {
  return viewer.role === "hr" || viewer.role === "admin";
}

const ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The team a query string names, when it names one at all; anything else means "your own". */
export function teamFromQuery(value: unknown): string | undefined {
  return typeof value === "string" && ID_PATTERN.test(value) ? value : undefined;
}

/** `path` with the query values that are set, e.g. "/app/leave/calendar?month=2026-12&team=…". */
export function withQuery(path: string, values: Readonly<Record<string, string | undefined>>): string {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(values)) {
    if (value) {
      query.set(name, value);
    }
  }
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}
