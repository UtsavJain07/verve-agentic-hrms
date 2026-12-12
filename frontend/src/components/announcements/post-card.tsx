"use client";

import { useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import { formatPostTime } from "@/lib/announcements/format";
import type { PostView, ReactionKind } from "@/lib/announcements/types";
import { Markdown } from "@/lib/markdown/render";
import { cn } from "@/lib/utils";

import { AudienceChips } from "./audience-chips";
import { ImportantBadge, PinnedBadge, PostStatusBadge } from "./post-badges";
import { ReactionBar } from "./reaction-bar";

/** Posts longer than this open folded, with "Read the rest" to unfold them. */
const FOLD_AT = 1_200;

/** Who wrote it and when it went out (or is due to). */
export function PostByline({ post }: { post: PostView }) {
  const when = post.publishedAt ?? post.publishAt;
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-fg-muted">
      {post.author && (
        <>
          <TileAvatar name={post.author.name} color={post.author.tileColor} size="xs" />
          <span className="text-fg">{post.author.name}</span>
        </>
      )}
      {when && (
        <>
          {post.author && <span aria-hidden>·</span>}
          <time dateTime={when}>{post.status === "scheduled" ? `Goes out ${formatPostTime(when)}` : formatPostTime(when)}</time>
        </>
      )}
    </p>
  );
}

/** The post's text, folded when it is long so the feed stays easy to scan. */
export function PostBody({ post, className }: { post: PostView; className?: string }) {
  const long = post.body.length > FOLD_AT;
  const [open, setOpen] = useState(!long);
  const bodyId = `post-body-${post.id}`;
  return (
    <div className={cn("flex flex-col gap-2", className)}>
      <div id={bodyId} className={cn("relative", !open && "max-h-72 overflow-hidden")}>
        <Markdown source={post.body} />
        {!open && <span aria-hidden className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-linear-to-t from-surface-1 to-transparent" />}
      </div>
      {long && (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
          className="flex w-fit cursor-pointer items-center gap-1 rounded-tile text-sm text-terracotta underline-offset-4 hover:underline"
        >
          {open ? "Show less" : "Read the rest"}
          <ChevronDown aria-hidden className={cn("size-4 transition-transform duration-ui motion-reduce:transition-none", open && "rotate-180")} />
        </button>
      )}
    </div>
  );
}

interface PostCardProps {
  post: PostView;
  /** Reacting is offered on published posts when given. */
  onToggleReaction?: (post: PostView, kind: ReactionKind) => void;
  /** Buttons for the people who manage posts (edit, archive). */
  actions?: ReactNode;
}

/** A post in the feed: who wrote it and when, its badges and audience, the text, and the reactions. */
export function PostCard({ post, onToggleReaction, actions }: PostCardProps) {
  const headingId = `post-${post.id}`;
  return (
    <article aria-labelledby={headingId} className="glaze flex flex-col gap-4 rounded-card p-5 sm:p-6" data-testid="post-card" data-post-id={post.id}>
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <PostByline post={post} />
          <div className="flex flex-wrap gap-1.5">
            {post.status !== "published" && <PostStatusBadge status={post.status} />}
            {post.pinned && <PinnedBadge />}
            {post.priority === "important" && <ImportantBadge />}
          </div>
        </div>
        <h2 id={headingId} className="text-xl break-words text-fg">
          {post.title}
        </h2>
        <AudienceChips audience={post.audience} />
      </header>
      <PostBody post={post} />
      {(onToggleReaction && post.status === "published") || actions ? (
        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-grout pt-4">
          {onToggleReaction && post.status === "published" ? (
            <ReactionBar reactions={post.reactions} onToggle={(kind) => onToggleReaction(post, kind)} label={`Reactions to “${post.title}”`} />
          ) : (
            <span />
          )}
          {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
        </footer>
      ) : null}
    </article>
  );
}
