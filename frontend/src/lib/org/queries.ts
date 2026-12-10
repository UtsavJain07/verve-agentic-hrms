import { queryOptions } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

/** The deepest the API goes in one answer; deeper branches are fetched on their own. */
export const ORG_DEPTH = 6;

/** The org chart below `root` (the top of the company when null), as deep as the API allows. */
export function orgTreeOptions(root: string | null = null) {
  return queryOptions({
    queryKey: queryKeys.org.tree(root, ORG_DEPTH),
    queryFn: ({ signal }) =>
      unwrap(api.GET("/org/tree", { params: { query: { depth: ORG_DEPTH, root: root ?? undefined } }, signal })),
    staleTime: 30_000,
  });
}
