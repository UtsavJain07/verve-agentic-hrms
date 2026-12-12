"use client";

import { useState } from "react";
import { Archive, PenLine, Trash2 } from "lucide-react";

import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import type { PostView } from "@/lib/announcements/types";
import { describeFailure, type ProblemMessage } from "@/lib/problem-messages";

interface PostActionsProps {
  post: PostView;
  /** Opens the composer on the post; `trigger` takes focus back when it closes. */
  onEdit: (post: PostView, trigger: HTMLElement) => void;
  /** Starts loading the composer before it is needed. */
  onPreloadComposer?: () => void;
  /** Takes a scheduled or published post out of the feed; settles once the API has. */
  onArchive: (post: PostView) => Promise<unknown>;
  /** Deletes a draft; settles once the API has. */
  onDelete: (post: PostView) => Promise<unknown>;
}

type Action = "archive" | "delete";

/** What the people who manage posts can do with one: edit it, archive it once out, or delete it while a draft. */
export function PostActions({ post, onEdit, onPreloadComposer, onArchive, onDelete }: PostActionsProps) {
  const [confirming, setConfirming] = useState<Action | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<ProblemMessage | null>(null);
  const canArchive = post.status === "scheduled" || post.status === "published";

  async function run(action: Action) {
    setPending(true);
    setFailure(null);
    try {
      await (action === "archive" ? onArchive(post) : onDelete(post));
      setConfirming(null);
    } catch (error) {
      setFailure(describeFailure(error));
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      {post.status !== "archived" && (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={(event) => onEdit(post, event.currentTarget)}
          onPointerEnter={onPreloadComposer}
          onFocus={onPreloadComposer}
          aria-label={`Edit “${post.title}”`}
        >
          <PenLine aria-hidden />
          Edit
        </Button>
      )}
      {canArchive && (
        <Button type="button" variant="ghost" size="sm" aria-label={`Archive “${post.title}”`} onClick={() => setConfirming("archive")}>
          <Archive aria-hidden />
          Archive
        </Button>
      )}
      {post.status === "draft" && (
        <Button type="button" variant="ghost" size="sm" aria-label={`Delete “${post.title}”`} onClick={() => setConfirming("delete")}>
          <Trash2 aria-hidden />
          Delete
        </Button>
      )}
      {confirming && (
        <ConfirmDialog
          title={confirming === "archive" ? `Archive “${post.title}”?` : `Delete the draft “${post.title}”?`}
          description={
            confirming === "archive"
              ? `It leaves the feed for everyone${post.pinned ? " and is no longer pinned" : ""}. It stays in the archived list.`
              : "The draft is removed for good."
          }
          confirmLabel={confirming === "archive" ? "Archive" : "Delete draft"}
          pendingLabel={confirming === "archive" ? "Archiving…" : "Deleting…"}
          pending={pending}
          onConfirm={() => void run(confirming)}
          onCancel={() => {
            setConfirming(null);
            setFailure(null);
          }}
          alert={failure && <FailureAlert title={failure.title} detail={failure.detail} />}
        />
      )}
    </>
  );
}
