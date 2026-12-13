import { infiniteQueryOptions, keepPreviousData, queryOptions, type InfiniteData } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

import { checklistsParams, type BoardFilters } from "./board";
import { toChecklistCardView, toChecklistView, toMyTaskView, toTemplateView } from "./mappers";
import type { ChecklistCardView } from "./types";

/*
 * What the onboarding pages read. Each answer is turned into the pages' own
 * view as it arrives, so the cache holds exactly what the components draw.
 */

/** Checklists per page of the board. */
export const CHECKLISTS_PAGE_SIZE = 25;

export interface ChecklistsPage {
  items: ChecklistCardView[];
  next_cursor: string | null;
}

export type ChecklistsData = InfiniteData<ChecklistsPage>;

/** The board's checklists, a page at a time, earliest joining or last working day first. */
export function checklistsOptions(filters: BoardFilters) {
  return infiniteQueryOptions({
    queryKey: queryKeys.onboarding.checklists(checklistsParams(filters)),
    queryFn: async ({ pageParam, signal }): Promise<ChecklistsPage> => {
      const page = await unwrap(
        api.GET("/onboarding/checklists", {
          params: {
            query: {
              kind: filters.kind === "all" ? undefined : filters.kind,
              status: filters.status === "all" ? undefined : filters.status,
              cursor: pageParam ?? undefined,
              limit: CHECKLISTS_PAGE_SIZE,
            },
          },
          signal,
        }),
      );
      return { items: page.items.map(toChecklistCardView), next_cursor: page.next_cursor };
    },
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    // New filters keep showing the previous checklists until their own arrive.
    placeholderData: keepPreviousData,
  });
}

/** Every checklist of the board, in the API's order. */
export function checklistsOf(data: ChecklistsData | undefined): ChecklistCardView[] {
  return data?.pages.flatMap((page) => page.items) ?? [];
}

/** One checklist with its tasks, and what the viewer may do with each. */
export function checklistOptions(id: string) {
  return queryOptions({
    queryKey: queryKeys.onboarding.checklist(id),
    queryFn: async ({ signal }) => toChecklistView(await unwrap(api.GET("/onboarding/checklists/{checklist_id}", { params: { path: { checklist_id: id } }, signal }))),
  });
}

/** The viewer's open tasks, their groups' tasks included (HR's for HR, IT's for admins). */
export function myTasksOptions() {
  return queryOptions({
    queryKey: queryKeys.onboarding.myTasks,
    queryFn: async ({ signal }) => (await unwrap(api.GET("/onboarding/tasks", { signal }))).map(toMyTaskView),
  });
}

/** Every checklist template with its tasks, for the template editor. */
export function templatesOptions() {
  return queryOptions({
    queryKey: queryKeys.onboarding.templates,
    queryFn: async ({ signal }) => (await unwrap(api.GET("/onboarding/templates", { signal }))).map(toTemplateView),
  });
}
