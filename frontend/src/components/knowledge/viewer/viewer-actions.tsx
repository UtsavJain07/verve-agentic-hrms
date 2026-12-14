"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Archive, BookOpenCheck, Download, FileUp, MessageCircleQuestionMark, Trash } from "lucide-react";

import { FailureAlert } from "@/components/performance/failure-alert";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { formatLongDate } from "@/lib/knowledge/dates";
import { useArchiveDocument, useDiscardVersion, usePublishVersion } from "@/lib/knowledge/mutations";
import { isFinished } from "@/lib/knowledge/pipeline";
import { versionFileHref } from "@/lib/knowledge/queries";
import type { DocumentView, VersionView } from "@/lib/knowledge/types";
import { describeFailure } from "@/lib/problem-messages";

type Confirming = "publish" | "discard" | "archive" | null;

interface ViewerActionsProps {
  policy: DocumentView;
  /** The version on the page. */
  version: VersionView;
  manages: boolean;
  /** The API's today, to say whether publishing puts the draft in force or schedules it. */
  today: string;
  onAsk: () => void;
  onUpload: () => void;
  /** The id of "Upload a new version", for focus to come back to it. */
  uploadId?: string;
}

/** What publishing this draft does, in a sentence. */
function publishText(version: VersionView, today: string): string {
  return version.effectiveFrom > today
    ? `Everyone it is for can read it at once, and it takes effect on ${formatLongDate(version.effectiveFrom)}. Until then the version in force stays in force.`
    : `It is in force from ${formatLongDate(version.effectiveFrom)} for everyone it is for, and search answers from it.`;
}

/**
 * The buttons under a policy's facts. Everyone may download the original
 * file and ask about the policy. The people who manage policies upload a
 * new version, and publish or discard a draft, or archive the policy; each
 * of those asks first, focus starting on the safe choice.
 */
export function ViewerActions({ policy, version, manages, today, onAsk, onUpload, uploadId }: ViewerActionsProps) {
  const router = useRouter();
  const [confirming, setConfirming] = useState<Confirming>(null);
  const publish = usePublishVersion();
  const discard = useDiscardVersion();
  const archive = useArchiveDocument(policy.id);

  const isDraft = version.status === "draft";
  const archived = policy.archived;
  const canPublish = manages && isDraft && version.ingestStatus === "indexed";
  // A draft still being read is left to finish: discarding it then could race the reading.
  const canDiscard = manages && isDraft && isFinished(version.ingestStatus);
  const canUpload = manages && !archived && policy.draft === null;
  const canArchive = manages && !archived && !isDraft;
  const canAsk = !archived && policy.current !== null;

  function close() {
    setConfirming(null);
    publish.reset();
    discard.reset();
    archive.reset();
  }

  function confirmPublish() {
    publish.mutate({ versionId: version.id, version: version.version }, { onSuccess: () => setConfirming(null) });
  }

  function confirmDiscard() {
    const others = policy.versions.some((other) => other.id !== version.id);
    discard.mutate(
      { versionId: version.id },
      {
        onSuccess: () => {
          setConfirming(null);
          // Without the draft, the page shows the version in force; a policy that was only the draft is gone.
          router.replace(others ? `/app/knowledge/${encodeURIComponent(policy.id)}` : "/app/knowledge");
        },
      },
    );
  }

  function confirmArchive() {
    archive.mutate({ version: policy.version }, { onSuccess: () => setConfirming(null) });
  }

  return (
    <div className="flex flex-wrap gap-3" data-testid="viewer-actions">
      <Button asChild variant="secondary">
        <a href={versionFileHref(version.id)} download={version.filename}>
          <Download aria-hidden />
          Download original
        </a>
      </Button>
      {canAsk && (
        <Button type="button" variant="secondary" aria-haspopup="dialog" onClick={onAsk} data-testid="ask-document">
          <MessageCircleQuestionMark aria-hidden />
          Ask about this document
        </Button>
      )}
      {canUpload && (
        <Button id={uploadId} type="button" variant="secondary" aria-haspopup="dialog" onClick={onUpload} data-testid="upload-version">
          <FileUp aria-hidden />
          Upload a new version
        </Button>
      )}
      {canPublish && (
        <Button type="button" aria-haspopup="dialog" onClick={() => setConfirming("publish")} data-testid="publish-version">
          <BookOpenCheck aria-hidden />
          Publish
        </Button>
      )}
      {canDiscard && (
        <Button type="button" variant="ghost" aria-haspopup="dialog" onClick={() => setConfirming("discard")} data-testid="discard-version">
          <Trash aria-hidden />
          Discard draft
        </Button>
      )}
      {canArchive && (
        <Button type="button" variant="ghost" aria-haspopup="dialog" onClick={() => setConfirming("archive")} data-testid="archive-policy">
          <Archive aria-hidden />
          Archive
        </Button>
      )}

      {confirming === "publish" && (
        <ConfirmDialog
          title={`Publish version ${version.number} of ${version.title}?`}
          description={publishText(version, today)}
          confirmLabel="Publish"
          pendingLabel="Publishing…"
          cancelLabel="Not yet"
          pending={publish.isPending}
          onConfirm={confirmPublish}
          onCancel={close}
          alert={publish.error && <FailureAlert {...describeFailure(publish.error)} />}
        />
      )}
      {confirming === "discard" && (
        <ConfirmDialog
          title={`Discard the draft of ${version.title}?`}
          description={
            policy.versions.length > 1
              ? "The draft and its passages are deleted. The versions already published stay as they are."
              : "This draft is the policy's only version, so the policy is deleted with it."
          }
          confirmLabel="Discard draft"
          pendingLabel="Discarding…"
          pending={discard.isPending}
          onConfirm={confirmDiscard}
          onCancel={close}
          alert={discard.error && <FailureAlert {...describeFailure(discard.error)} />}
        />
      )}
      {confirming === "archive" && (
        <ConfirmDialog
          title={`Archive ${policy.title}?`}
          description="It leaves the library and search stops answering from it. The people who manage policies can still open it."
          confirmLabel="Archive"
          pendingLabel="Archiving…"
          pending={archive.isPending}
          onConfirm={confirmArchive}
          onCancel={close}
          alert={archive.error && <FailureAlert {...describeFailure(archive.error)} />}
        />
      )}
    </div>
  );
}
