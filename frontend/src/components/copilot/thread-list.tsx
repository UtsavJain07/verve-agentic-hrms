"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { MessageSquarePlus } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { momentText } from "@/lib/copilot/format";
import { threadsOptions } from "@/lib/copilot/queries";
import { VERA_PAGE } from "@/lib/copilot/shortcut";
import { cn } from "@/lib/utils";

/** The Vera page's address for one conversation. */
export function threadHref(threadId: string): string {
  return `${VERA_PAGE}?thread=${threadId}`;
}

interface ThreadListProps {
  /** The conversation on screen; null for a new one. */
  selectedId: string | null;
  /** Clears the conversation for a new one. */
  onNew: () => void;
}

/**
 * The asker's conversations on the Vera page, newest first, each a link to
 * itself (`?thread=`), the one on screen marked as current. One still
 * answering, or waiting for a decision, says so. "New conversation" starts
 * afresh.
 */
export function ThreadList({ selectedId, onNew }: ThreadListProps) {
  const threads = useQuery(threadsOptions());
  const items = threads.data?.items ?? [];

  return (
    <nav aria-labelledby="vera-threads-title" data-testid="vera-threads" className="flex min-w-0 flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 id="vera-threads-title" className="eyebrow">
          Conversations
        </h2>
        <Button type="button" variant="secondary" size="sm" onClick={onNew} disabled={selectedId === null}>
          <MessageSquarePlus aria-hidden />
          New conversation
        </Button>
      </div>
      {threads.isPending ? (
        <div className="flex flex-col gap-2" data-testid="vera-threads-loading">
          {[0, 1, 2].map((row) => (
            <Skeleton key={row} className="h-14" />
          ))}
        </div>
      ) : threads.isError ? (
        <InlineProblem error={threads.error} onRetry={() => void threads.refetch()} />
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">No conversations yet. Ask Vera something to start one.</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {items.map((thread) => {
            const current = thread.id === selectedId;
            const open = Boolean(thread.open_run_id);
            return (
              <li key={thread.id}>
                <Link
                  href={threadHref(thread.id)}
                  scroll={false}
                  aria-current={current ? "page" : undefined}
                  data-testid="vera-thread"
                  className={cn(
                    "flex flex-col gap-0.5 rounded-tile border px-3 py-2 transition-colors duration-hover",
                    current ? "border-lapis/40 bg-lapis/10" : "border-transparent hover:border-grout hover:bg-surface-1",
                  )}
                >
                  <span className="line-clamp-2 text-md text-fg [overflow-wrap:anywhere]">{thread.title}</span>
                  <span className="flex items-center gap-1.5 text-xs text-fg-muted">
                    {open && <span aria-hidden className="size-1.5 rounded-full bg-marigold" />}
                    {open ? "In progress · " : ""}
                    {momentText(thread.updated_at)}
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </nav>
  );
}
