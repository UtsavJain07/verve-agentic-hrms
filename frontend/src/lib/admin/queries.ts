import { infiniteQueryOptions, keepPreviousData } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { Role } from "@/lib/api/types";

/** Users per page; the API allows up to 100. */
export const USERS_PAGE_SIZE = 50;

/** A type alias, so it fits the query key's record type. */
export type UsersQuery = {
  q?: string;
  role?: Role;
};

/** Every user who can (or could) sign in, ordered by email, a page at a time. */
export function adminUsersOptions(filters: UsersQuery) {
  return infiniteQueryOptions({
    queryKey: queryKeys.adminUsers.list(filters),
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/admin/users", {
          params: { query: { ...filters, cursor: pageParam ?? undefined, limit: USERS_PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    placeholderData: keepPreviousData,
  });
}
