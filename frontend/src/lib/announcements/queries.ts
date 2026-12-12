import { infiniteQueryOptions, type InfiniteData } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";

import { toPostView } from "./mappers";
import type { PostView } from "./types";

/*
 * What the announcements page reads: the feed (published posts, the pinned
 * one first, then newest) and, for the people who manage posts, the drafts,
 * scheduled and archived lists. Each answer becomes the page's own view of
 * posts as it arrives, so the cache holds what the components draw.
 */

/** Posts per page. */
export const POSTS_PAGE_SIZE = 20;

/** The lists besides the feed, for the people who manage posts. */
export type PostListStatus = "draft" | "scheduled" | "archived";

export interface PostsPage {
  items: PostView[];
  next_cursor: string | null;
}

export type PostsData = InfiniteData<PostsPage>;

/** The feed with no status, or one of the managers' lists. */
export function postsOptions(status: PostListStatus | null) {
  const params = status === null ? {} : { status };
  return infiniteQueryOptions({
    queryKey: queryKeys.announcements.list(params),
    queryFn: async ({ pageParam, signal }): Promise<PostsPage> => {
      const page = await unwrap(
        api.GET("/announcements", {
          params: { query: { ...params, cursor: pageParam ?? undefined, limit: POSTS_PAGE_SIZE } },
          signal,
        }),
      );
      return { items: page.items.map((post) => toPostView(post)), next_cursor: page.next_cursor };
    },
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}

/** Every post of a list, in the API's order. */
export function postsOf(data: PostsData | undefined): PostView[] {
  return data?.pages.flatMap((page) => page.items) ?? [];
}

/** The list with one post changed (by id) wherever it appears; other pages are untouched. */
export function withPost(data: PostsData | undefined, postId: string, change: (post: PostView) => PostView): PostsData | undefined {
  if (data === undefined) {
    return data;
  }
  return {
    ...data,
    pages: data.pages.map((page) =>
      page.items.some((post) => post.id === postId) ? { ...page, items: page.items.map((post) => (post.id === postId ? change(post) : post)) } : page,
    ),
  };
}
