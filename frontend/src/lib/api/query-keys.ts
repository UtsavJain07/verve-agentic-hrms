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
} as const;
