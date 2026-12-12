import { infiniteQueryOptions, keepPreviousData, queryOptions, skipToken, type InfiniteData } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys, type GoalsParams } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import type { ReviewsPage } from "@/lib/api/types";

import { toCycleView, toGoalView, toNineBoxBoard, toReviewView } from "./mappers";
import type { GoalView, ReviewScope, ReviewView } from "./types";

/*
 * What the performance pages read. Each answer is turned into the pages'
 * own view as it arrives, so the cache holds exactly what the components
 * draw, and an optimistic change (a check-in, a 9-box move) is made with the
 * same helpers the components are tested with.
 */

/** Goals per page of a list. */
export const GOALS_PAGE_SIZE = 25;
/** Reviews per request; a list longer than this is read a page at a time until it is whole. */
const REVIEWS_PAGE_SIZE = 100;
/** A cycle's review list never needs more than this many pages (10,000 reviews). */
const MAX_REVIEW_PAGES = 100;

export interface GoalsPage {
  items: GoalView[];
  next_cursor: string | null;
}

export type GoalsData = InfiniteData<GoalsPage>;

/** Every review cycle, as the API orders them; cycles change rarely, so they stay fresh for a minute. */
export function cyclesOptions() {
  return queryOptions({
    queryKey: queryKeys.performance.cycles,
    queryFn: async ({ signal }) => (await unwrap(api.GET("/performance/cycles", { signal }))).map(toCycleView),
    staleTime: 60_000,
  });
}

/**
 * Goals, a page at a time: the viewer's own (`mine`), their reports' down the
 * line (`team`) or everyone's (`all`, for HR), narrowed to a cycle or a
 * person. Cycle names are added when the cards are drawn.
 */
export function goalsOptions(params: GoalsParams) {
  return infiniteQueryOptions({
    queryKey: queryKeys.performance.goals(params),
    queryFn: async ({ pageParam, signal }): Promise<GoalsPage> => {
      const page = await unwrap(
        api.GET("/performance/goals", {
          params: { query: { ...params, cursor: pageParam ?? undefined, limit: GOALS_PAGE_SIZE } },
          signal,
        }),
      );
      return { items: page.items.map((goal) => toGoalView(goal)), next_cursor: page.next_cursor };
    },
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    // A new filter keeps showing the previous goals until its own arrive.
    placeholderData: keepPreviousData,
  });
}

/** Every goal of a list, in the API's order (newest first). */
export function goalsOf(data: GoalsData | undefined): GoalView[] {
  return data?.pages.flatMap((page) => page.items) ?? [];
}

/** The list with one goal replaced (by id) wherever it appears; other pages are untouched. */
export function withGoal(data: GoalsData | undefined, goalId: string, change: (goal: GoalView) => GoalView): GoalsData | undefined {
  if (data === undefined) {
    return data;
  }
  return {
    ...data,
    pages: data.pages.map((page) =>
      page.items.some((goal) => goal.id === goalId) ? { ...page, items: page.items.map((goal) => (goal.id === goalId ? change(goal) : goal)) } : page,
    ),
  };
}

/** A goal, read on its own (for the drawer after a refusal, so it edits the latest version). */
export function goalOptions(goalId: string) {
  return queryOptions({
    queryKey: queryKeys.performance.goal(goalId),
    queryFn: async ({ signal }) => toGoalView(await unwrap(api.GET("/performance/goals/{goal_id}", { params: { path: { goal_id: goalId } }, signal }))),
  });
}

/** A cycle's reviews in one scope, read whole (a page of a hundred at a time), or nothing while no cycle is chosen. */
export function reviewsOptions(cycleId: string | null, scope: ReviewScope) {
  return queryOptions({
    queryKey: queryKeys.performance.reviews(cycleId ?? "", scope),
    queryFn:
      cycleId === null
        ? skipToken
        : async ({ signal }): Promise<ReviewView[]> => {
            const reviews: ReviewView[] = [];
            let cursor: string | null = null;
            for (let page = 0; page < MAX_REVIEW_PAGES; page += 1) {
              const answer: ReviewsPage = await unwrap(
                api.GET("/performance/cycles/{cycle_id}/reviews", {
                  params: { path: { cycle_id: cycleId }, query: { scope, cursor: cursor ?? undefined, limit: REVIEWS_PAGE_SIZE } },
                  signal,
                }),
              );
              reviews.push(...answer.items.map(toReviewView));
              cursor = answer.next_cursor;
              if (cursor === null) {
                break;
              }
            }
            return reviews;
          },
  });
}

/** One cycle's 9-box for a department (or, with null, everyone the viewer calibrates), or nothing while no cycle is chosen. */
export function nineBoxOptions(cycleId: string | null, departmentId: string | null) {
  return queryOptions({
    queryKey: queryKeys.performance.ninebox(cycleId ?? "", departmentId),
    queryFn:
      cycleId === null
        ? skipToken
        : async ({ signal }) =>
            toNineBoxBoard(
              await unwrap(
                api.GET("/performance/ninebox", {
                  params: { query: { cycle: cycleId, department: departmentId ?? undefined } },
                  signal,
                }),
              ),
            ),
    // Another cycle or department keeps the previous board on screen until its own arrives.
    placeholderData: keepPreviousData,
  });
}
