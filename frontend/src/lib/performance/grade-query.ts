import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

/**
 * The grade ladder, lowest rank first. It changes about never, so one read
 * serves every form opened in the next ten minutes. Only the hire and edit
 * forms import this, so it loads with them.
 */
export function gradesOptions() {
  return queryOptions({
    queryKey: queryKeys.grades,
    queryFn: ({ signal }) => unwrap(api.GET("/grades", { signal })),
    staleTime: 10 * 60_000,
  });
}
