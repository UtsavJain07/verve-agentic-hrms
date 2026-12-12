"use client";

import type { ReactNode } from "react";
import { Pin } from "lucide-react";

import { Tile } from "@/components/verve/tile";
import type { PostView, ReactionKind } from "@/lib/announcements/types";

import { AudienceChips } from "./audience-chips";
import { ImportantBadge } from "./post-badges";
import { PostBody, PostByline } from "./post-card";
import { ReactionBar } from "./reaction-bar";
import styles from "./pinned-hero.module.css";

interface PinnedHeroProps {
  post: PostView;
  onToggleReaction?: (post: PostView, kind: ReactionKind) => void;
  actions?: ReactNode;
}

/** The pinned post at the top of the feed: a large glazed tile that catches the light once as it arrives. */
export function PinnedHero({ post, onToggleReaction, actions }: PinnedHeroProps) {
  const headingId = `post-${post.id}`;
  return (
    <Tile accent="terracotta" tilt={false} className="enter-tile" data-testid="pinned-hero" data-post-id={post.id}>
      <span aria-hidden className={styles.sweep} />
      <article aria-labelledby={headingId} className="relative flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="eyebrow flex items-center gap-1.5">
            <Pin aria-hidden className="size-3.5 text-terracotta" />
            Pinned
          </p>
          {post.priority === "important" && <ImportantBadge />}
        </div>
        <h2 id={headingId} className="text-2xl break-words text-fg sm:text-3xl">
          {post.title}
        </h2>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <PostByline post={post} />
          <AudienceChips audience={post.audience} />
        </div>
        <PostBody post={post} className="max-w-prose" />
        {(onToggleReaction || actions) && (
          <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-grout pt-4">
            {onToggleReaction ? (
              <ReactionBar reactions={post.reactions} onToggle={(kind) => onToggleReaction(post, kind)} label={`Reactions to “${post.title}”`} />
            ) : (
              <span />
            )}
            {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
          </footer>
        )}
      </article>
    </Tile>
  );
}
