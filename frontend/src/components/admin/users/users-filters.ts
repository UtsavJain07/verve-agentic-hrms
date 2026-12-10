import { parseAsString, parseAsStringLiteral, useQueryStates, type Values } from "nuqs";

import type { UsersQuery } from "@/lib/admin/queries";
import type { Role } from "@/lib/api/types";

/* The user list's search and role filter live in the URL, so a filtered list can be shared and restored. */

export const ROLES = ["employee", "manager", "hr", "admin"] as const satisfies readonly Role[];

export const usersFilterParsers = {
  q: parseAsString.withDefault(""),
  role: parseAsStringLiteral(ROLES),
};

export type UsersFilters = Values<typeof usersFilterParsers>;

export function useUsersFilters() {
  return useQueryStates(usersFilterParsers, { history: "replace" });
}

/** The API query for the URL's filters; blank search text is not sent. */
export function toUsersQuery(filters: UsersFilters): UsersQuery {
  const query: UsersQuery = {};
  const q = filters.q.trim().slice(0, 100);
  if (q !== "") {
    query.q = q;
  }
  if (filters.role) {
    query.role = filters.role;
  }
  return query;
}
