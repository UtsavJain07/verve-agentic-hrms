/*
 * Every TanStack Query cache key in one place. Keys are arrays that start
 * broad and get narrower, so invalidating a prefix (say ["people"]) refreshes
 * every list and profile below it after a change.
 */

export interface PeopleListParams {
  q?: string;
  department_id?: string;
  location_id?: string;
  status?: "active" | "notice" | "exited";
  manager_id?: string;
  sort?: "name" | "code" | "join_date";
}

export const queryKeys = {
  people: {
    all: ["people"] as const,
    list: (params: PeopleListParams) => ["people", "list", params] as const,
    detail: (id: string) => ["people", "detail", id] as const,
    compensation: (id: string) => ["people", "compensation", id] as const,
    timeline: (id: string) => ["people", "timeline", id] as const,
  },
  departments: ["departments"] as const,
  locations: ["locations"] as const,
  org: {
    all: ["org"] as const,
    tree: (root: string | null, depth: number) => ["org", "tree", root ?? "top", depth] as const,
  },
  audit: {
    all: ["audit"] as const,
    events: (filters: Record<string, string | undefined>) => ["audit", "events", filters] as const,
  },
  adminUsers: {
    all: ["admin-users"] as const,
    list: (filters: { q?: string; role?: string }) => ["admin-users", "list", filters] as const,
  },
  attendance: {
    all: ["attendance"] as const,
    /** One person's days from `from` to `to`; "me" for the signed-in person. */
    range: (employee: string, from: string, to: string) => ["attendance", "range", employee, from, to] as const,
    regularisations: ["attendance", "regularisations"] as const,
    team: (date: string | null) => ["attendance", "team", date ?? "today"] as const,
  },
  holidays: (year: number) => ["holidays", year] as const,
  leave: {
    all: ["leave"] as const,
    types: ["leave", "types"] as const,
    balances: ["leave", "balances"] as const,
    requests: ["leave", "requests"] as const,
    preview: (range: object) => ["leave", "preview", range] as const,
    calendar: (from: string, to: string) => ["leave", "calendar", from, to] as const,
  },
  availability: (from: string, to: string) => ["availability", from, to] as const,
  approvals: {
    all: ["approvals"] as const,
    inbox: ["approvals", "inbox"] as const,
    history: ["approvals", "history"] as const,
    detail: (id: string) => ["approvals", "detail", id] as const,
  },
  notifications: {
    all: ["notifications"] as const,
    list: ["notifications", "list"] as const,
  },
  adminEmails: ["admin-emails"] as const,
  adminJobs: (status: string) => ["admin-jobs", status] as const,
} as const;
