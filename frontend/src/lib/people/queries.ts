import { infiniteQueryOptions, keepPreviousData, queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys, type PeopleListParams } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

/* Queries the directory pages share: the people list and the lists that filter it. */

/** People per page. The API allows up to 100; 50 fills a screen or two of rows. */
export const PEOPLE_PAGE_SIZE = 50;

/** The directory, a page at a time: each page's next_cursor asks for the one after. */
export function peopleListOptions(params: PeopleListParams) {
  return infiniteQueryOptions({
    queryKey: queryKeys.people.list(params),
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET("/people", {
          params: { query: { ...params, cursor: pageParam ?? undefined, limit: PEOPLE_PAGE_SIZE } },
          signal,
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    // A new filter keeps showing the previous results (dimmed) until its own arrive.
    placeholderData: keepPreviousData,
  });
}

/** Departments rarely change, so they stay fresh for a minute. */
export function departmentsOptions() {
  return queryOptions({
    queryKey: queryKeys.departments,
    queryFn: ({ signal }) => unwrap(api.GET("/departments", { signal })),
    staleTime: 60_000,
  });
}

export function locationsOptions() {
  return queryOptions({
    queryKey: queryKeys.locations,
    queryFn: ({ signal }) => unwrap(api.GET("/locations", { signal })),
    staleTime: 60_000,
  });
}
