"use client";

import type { ReactNode } from "react";
import { FileText } from "lucide-react";

import { formatPostTime } from "@/lib/announcements/format";
import type { PostView } from "@/lib/announcements/types";
import { excerptOf } from "@/lib/markdown/plain-text";

import { AudienceChips } from "./audience-chips";
import { ImportantBadge, PinnedBadge, PostStatusBadge } from "./post-badges";

interface PostRowsProps {
  /** Drafts, scheduled or archived posts. */
  posts: readonly PostView[];
  /** Said when the list is empty. */
  empty: string;
  /** The buttons for each post (edit, publish, delete, archive). */
  actionsFor: (post: PostView) => ReactNode;
}

/** What a row says about when: "Goes out 11 Dec 2026, 09:30", "Published …", or nothing for a draft. */
function whenOf(post: PostView): string | null {
  if (post.status === "scheduled" && post.publishAt) {
    return `Goes out ${formatPostTime(post.publishAt)}`;
  }
  if (post.publishedAt) {
    return `Published ${formatPostTime(post.publishedAt)}`;
  }
  return null;
}

/** Posts that are not in the feed, as compact rows: the title, the start of the text, and what can be done. */
export function PostRows({ posts, empty, actionsFor }: PostRowsProps) {
  if (posts.length === 0) {
    return (
      <p className="flex items-center gap-3 rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
        <FileText aria-hidden className="size-4 shrink-0" />
        {empty}
      </p>
    );
  }
  return (
    <ul className="flex flex-col gap-grout">
      {posts.map((post) => {
        const when = whenOf(post);
        return (
          <li key={post.id} className="glaze flex flex-col gap-3 rounded-card p-4 sm:p-5" data-testid="post-row" data-post-id={post.id}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 flex-col gap-1">
                <h3 className="text-lg break-words text-fg">{post.title}</h3>
                {when && <p className="text-sm text-fg-muted">{when}</p>}
              </div>
              <div className="flex flex-wrap gap-1.5">
                <PostStatusBadge status={post.status} />
                {post.pinned && <PinnedBadge />}
                {post.priority === "important" && <ImportantBadge />}
              </div>
            </div>
            {post.body.trim() !== "" && <p className="line-clamp-2 text-md text-fg-muted">{excerptOf(post.body, 220)}</p>}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <AudienceChips audience={post.audience} />
              <div className="flex flex-wrap gap-2">{actionsFor(post)}</div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
