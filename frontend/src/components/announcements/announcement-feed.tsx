"use client";

import type { ReactNode } from "react";
import { LoaderCircle, Megaphone } from "lucide-react";

import { Button } from "@/components/ui/button";
import { splitPinned } from "@/lib/announcements/mappers";
import type { PostView, ReactionKind } from "@/lib/announcements/types";

import { PinnedHero } from "./pinned-hero";
import { PostCard } from "./post-card";

interface AnnouncementFeedProps {
  /** Published posts, newest first, the pinned one among them. */
  posts: readonly PostView[];
  onToggleReaction: (post: PostView, kind: ReactionKind) => void;
  /** Buttons for each post, for the people who manage posts. */
  actionsFor?: (post: PostView) => ReactNode;
  /** More posts can be fetched. */
  hasMore?: boolean;
  loadingMore?: boolean;
  onMore?: () => void;
}

/** The feed: the pinned post as the hero, then everything else, newest first. */
export function AnnouncementFeed({ posts, onToggleReaction, actionsFor, hasMore = false, loadingMore = false, onMore }: AnnouncementFeedProps) {
  const { pinned, rest } = splitPinned(posts);
  if (posts.length === 0) {
    return (
      <p className="flex items-center gap-3 rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
        <Megaphone aria-hidden className="size-4 shrink-0" />
        Nothing has been announced yet.
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-grout" data-testid="announcement-feed">
      {pinned && <PinnedHero post={pinned} onToggleReaction={onToggleReaction} actions={actionsFor?.(pinned)} />}
      {rest.length > 0 && (
        <ul aria-label={pinned ? "More announcements" : "Announcements"} className="flex flex-col gap-grout">
          {rest.map((post, index) => (
            <li key={post.id} className={index < 12 ? "enter-tile" : undefined} style={index < 12 ? { "--stagger": index + 1 } : undefined}>
              <PostCard post={post} onToggleReaction={onToggleReaction} actions={actionsFor?.(post)} />
            </li>
          ))}
        </ul>
      )}
      {hasMore && onMore && (
        <Button type="button" variant="secondary" className="w-fit self-center" disabled={loadingMore} onClick={onMore}>
          {loadingMore && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          {loadingMore ? "Loading…" : "Show older posts"}
        </Button>
      )}
    </div>
  );
}
