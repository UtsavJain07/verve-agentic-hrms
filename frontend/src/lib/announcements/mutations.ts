"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { ifMatch, unwrap } from "@/lib/api/request";
import { idempotencyKeys } from "@/lib/performance/idempotency";

import type { PostFields, PublishFields } from "./composer";
import { toPostView } from "./mappers";
import { withPost, type PostsData } from "./queries";
import { allReactions, toggled } from "./reactions";
import type { PostView, ReactionKind } from "./types";

/*
 * What the announcements page changes. A new post carries an
 * Idempotency-Key, edits the version they were made against (If-Match), and
 * publishing, archiving and reactions need neither. After each change the
 * lists are read again.
 */

/** Every list of posts (the feed and the managers' lists). */
const POST_LISTS = [...queryKeys.announcements.all, "list"] as const;

export interface ReactionToggle {
  post: PostView;
  kind: ReactionKind;
}

/**
 * Adds or takes back the viewer's reaction: the bar changes at once, then
 * shows the counts the API answers with (everyone's latest), or goes back
 * if the API refuses. Toggles run one after another, so a quick double
 * click ends where the viewer left it.
 */
export function useReaction() {
  const queryClient = useQueryClient();
  return useMutation({
    scope: { id: "announcement-reactions" },
    mutationFn: ({ post, kind }: ReactionToggle) => {
      const params = { path: { announcement_id: post.id, kind } };
      const mine = post.reactions.find((reaction) => reaction.kind === kind)?.mine ?? false;
      return unwrap(
        mine
          ? api.DELETE("/announcements/{announcement_id}/reactions/{kind}", { params })
          : api.PUT("/announcements/{announcement_id}/reactions/{kind}", { params }),
      );
    },
    onMutate: async ({ post, kind }) => {
      await queryClient.cancelQueries({ queryKey: POST_LISTS });
      const previous = queryClient.getQueriesData<PostsData>({ queryKey: POST_LISTS });
      queryClient.setQueriesData<PostsData>({ queryKey: POST_LISTS }, (data) =>
        withPost(data, post.id, (old) => ({ ...old, reactions: toggled(old.reactions, kind) })),
      );
      return { previous };
    },
    onError: (_error, _toggle, context) => {
      for (const [key, data] of context?.previous ?? []) {
        queryClient.setQueryData(key, data);
      }
    },
    onSuccess: (counts, { post }) => {
      const reactions = allReactions(counts);
      queryClient.setQueriesData<PostsData>({ queryKey: POST_LISTS }, (data) => withPost(data, post.id, (old) => ({ ...old, reactions })));
    },
  });
}

/** The composer's requests and the post actions: create, edit, publish, archive, delete. */
export function usePostRequests() {
  const queryClient = useQueryClient();
  const [keys] = useState(idempotencyKeys);
  const listsChanged = () => queryClient.invalidateQueries({ queryKey: queryKeys.announcements.all });
  return {
    async create(fields: PostFields): Promise<PostView> {
      const post = await unwrap(api.POST("/announcements", { params: { header: { "Idempotency-Key": keys.keyFor("post", fields) } }, body: fields }));
      keys.settled("post", fields);
      return toPostView(post);
    },
    async update(post: PostView, patch: Partial<PostFields> & { pinned?: boolean }): Promise<PostView> {
      const saved = await unwrap(
        api.PATCH("/announcements/{announcement_id}", {
          params: { path: { announcement_id: post.id }, header: { "If-Match": ifMatch(post.version) } },
          body: patch,
        }),
      );
      return toPostView(saved);
    },
    async publish(post: PostView, fields: PublishFields): Promise<PostView> {
      const saved = await unwrap(api.POST("/announcements/{announcement_id}/publish", { params: { path: { announcement_id: post.id } }, body: fields }));
      return toPostView(saved);
    },
    async archive(post: PostView): Promise<PostView> {
      const saved = await unwrap(api.POST("/announcements/{announcement_id}/archive", { params: { path: { announcement_id: post.id } } }));
      await listsChanged();
      return toPostView(saved);
    },
    async remove(post: PostView): Promise<void> {
      await unwrap(api.DELETE("/announcements/{announcement_id}", { params: { path: { announcement_id: post.id } } }));
      await listsChanged();
    },
    /** Reads every list again (after the composer saved, or found the post changed underneath it). */
    refresh: listsChanged,
  };
}
