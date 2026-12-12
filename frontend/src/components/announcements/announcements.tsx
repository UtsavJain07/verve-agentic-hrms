"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { LoaderCircle, SquarePen } from "lucide-react";
import { toast } from "sonner";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { usePostRequests, useReaction } from "@/lib/announcements/mutations";
import { postsOf, postsOptions, type PostListStatus } from "@/lib/announcements/queries";
import type { PostView, ReactionKind } from "@/lib/announcements/types";
import { announcementViewOf, type AnnouncementView } from "@/lib/announcements/views";
import { departmentsOptions, locationsOptions } from "@/lib/people/queries";
import { describeFailure } from "@/lib/problem-messages";
import { can } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { AnnouncementFeed } from "./announcement-feed";
import { AnnouncementsSkeleton } from "./announcements-skeleton";
import { PostActions } from "./post-actions";
import { PostRows } from "./post-rows";

/* The composer, with its preview and checks, loads when first opened. */
const loadComposer = () => import("./composer-drawer");
const ComposerDrawer = dynamic(loadComposer, { ssr: false });

const LISTS: Record<Exclude<AnnouncementView, "feed">, { status: PostListStatus; heading: string; empty: string }> = {
  drafts: { status: "draft", heading: "Drafts", empty: "No drafts. Posts saved without publishing wait here." },
  scheduled: { status: "scheduled", heading: "Scheduled", empty: "Nothing is scheduled to go out." },
  archived: { status: "archived", heading: "Archived", empty: "Nothing has been archived." },
};

interface Composing {
  /** The post being edited, or null while writing a new one. */
  post: PostView | null;
}

/**
 * The announcements page: the feed for everyone and, for the people who
 * manage posts, the composer and the drafts, scheduled and archived lists.
 * The tabs between those lists are drawn by the server page above this view
 * (announcement-views.tsx); the view follows the same `?view=`.
 */
export function Announcements() {
  const viewer = useViewer();
  const manages = can(viewer, "announcements.manage");
  const searchParams = useSearchParams();
  // Only the people who manage posts have the other lists; anyone else always sees the feed.
  const view: AnnouncementView = manages ? announcementViewOf(searchParams.get("view")) : "feed";
  const list = view === "feed" ? null : LISTS[view];
  const posts = useInfiniteQuery(postsOptions(list?.status ?? null));
  const reaction = useReaction();
  const requests = usePostRequests();
  const clock = useApiClock();
  const departments = useQuery({ ...departmentsOptions(), enabled: manages });
  const locations = useQuery({ ...locationsOptions(), enabled: manages });
  const [composing, setComposing] = useState<Composing | null>(null);
  const trigger = useRef<HTMLElement | null>(null);

  const shown = postsOf(posts.data);
  // The composer edits the post as the list has it now, so a reload after someone else's change reaches it.
  const composed = composing?.post ? (shown.find((post) => post.id === composing.post?.id) ?? composing.post) : null;

  function compose(post: PostView | null, from: HTMLElement) {
    trigger.current = from;
    setComposing({ post });
  }

  function toggleReaction(post: PostView, kind: ReactionKind) {
    reaction.mutate(
      { post, kind },
      { onError: (error) => toast.error("Your reaction was not saved", { description: describeFailure(error).detail }) },
    );
  }

  /** After a post leaves the list it was in, focus goes to the list's tab rather than to nowhere. */
  function focusCurrentView() {
    document.querySelector<HTMLElement>('nav[aria-label="Announcement views"] [aria-current="page"]')?.focus();
  }

  function saved(post: PostView, created: boolean) {
    setComposing(null);
    const what = post.status === "published" ? "published" : post.status === "scheduled" ? "scheduled" : created ? "saved as a draft" : "saved";
    toast.success(`“${post.title}” ${what}`);
    void requests.refresh();
  }

  const actionsFor = manages
    ? (post: PostView) => (
        <PostActions
          post={post}
          onEdit={(edited, from) => compose(edited, from)}
          onPreloadComposer={() => void loadComposer()}
          onArchive={(archived) =>
            requests.archive(archived).then(() => {
              toast.success(`“${archived.title}” archived`);
              focusCurrentView();
            })
          }
          onDelete={(deleted) =>
            requests.remove(deleted).then(() => {
              toast.success(`“${deleted.title}” deleted`);
              focusCurrentView();
            })
          }
        />
      )
    : undefined;

  return (
    <div className="flex flex-col gap-6">
      {manages && (
        <Button
          className="self-end"
          onPointerEnter={() => void loadComposer()}
          onFocus={() => void loadComposer()}
          onClick={(event) => compose(null, event.currentTarget)}
        >
          <SquarePen aria-hidden />
          New post
        </Button>
      )}

      {posts.isPending ? (
        <AnnouncementsSkeleton />
      ) : posts.isError ? (
        <InlineProblem error={posts.error} onRetry={() => void posts.refetch()} />
      ) : list === null ? (
        <AnnouncementFeed
          posts={shown}
          onToggleReaction={toggleReaction}
          actionsFor={actionsFor}
          hasMore={posts.hasNextPage}
          loadingMore={posts.isFetchingNextPage}
          onMore={() => void posts.fetchNextPage()}
        />
      ) : (
        <section aria-labelledby="post-list-heading" className="flex flex-col gap-4">
          <h2 id="post-list-heading" className="text-xl text-fg">
            {list.heading}
          </h2>
          <PostRows posts={shown} empty={list.empty} actionsFor={actionsFor ?? (() => null)} />
          {posts.hasNextPage && (
            <Button variant="secondary" className="w-fit self-center" disabled={posts.isFetchingNextPage} onClick={() => void posts.fetchNextPage()}>
              {posts.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
              {posts.isFetchingNextPage ? "Loading…" : "Show more"}
            </Button>
          )}
        </section>
      )}

      {composing && (
        <ComposerDrawer
          post={composed}
          departments={departments.data ?? []}
          locations={locations.data ?? []}
          requests={requests}
          now={() => Date.now() + (clock.data?.offsetMs ?? 0)}
          onSaved={saved}
          onStale={() => void requests.refresh()}
          onClose={() => setComposing(null)}
          returnFocus={trigger}
        />
      )}
    </div>
  );
}
