"use client";

import { useState, type FormEvent, type ReactNode, type RefObject } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, CircleCheck, LoaderCircle } from "lucide-react";

import { PipelineViz } from "@/components/knowledge/pipeline/pipeline-viz";
import { useStageQueue } from "@/components/knowledge/pipeline/use-stage-queue";
import { FailureAlert } from "@/components/performance/failure-alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { queryKeys } from "@/lib/api/query-keys";
import type { SaveAlert } from "@/lib/forms/save-failure";
import { formatLongDate } from "@/lib/knowledge/dates";
import { useDiscardVersion, usePublishVersion } from "@/lib/knowledge/mutations";
import { isFinished, snapshotOf } from "@/lib/knowledge/pipeline";
import { versionOptions } from "@/lib/knowledge/queries";
import type { VersionView } from "@/lib/knowledge/types";
import { useStreamEvent } from "@/lib/notifications/stream-bus";
import { describeFailure } from "@/lib/problem-messages";

/** An upload the API has taken: the version being read, and the policy it belongs to. */
export interface Started {
  documentId: string;
  versionId: string;
  title: string;
}

interface UploadFrameProps {
  title: string;
  /** Under the title while the form shows. */
  description: string;
  eyebrow?: string;
  /** The form's fields. */
  fields: ReactNode;
  /** Checks the form and uploads; the upload that started, or null when it did not. */
  onSubmit: () => Promise<Started | null>;
  saving: boolean;
  alert: SaveAlert | null;
  /** The API's today, to say whether publishing puts the version in force or schedules it. */
  today: string;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement | null>;
}

/**
 * The upload drawer around its form: first the form, then, once the API has
 * the file, the file being read stage by stage (live, with a poll every
 * second while unfinished), and when it is ready "Open the document" and
 * "Publish". Publishing here needs no second confirmation: the drawer has
 * just shown what is published and from when, and the button says it.
 */
export function UploadFrame({ title, description, eyebrow, fields, onSubmit, saving, alert, today, onClose, returnFocus }: UploadFrameProps) {
  const queryClient = useQueryClient();
  const [started, setStarted] = useState<Started | null>(null);
  const [published, setPublished] = useState<VersionView | null>(null);
  const version = useQuery({ ...versionOptions(started?.versionId ?? ""), enabled: started !== null });
  const step = useStageQueue(version.data ? snapshotOf(version.data) : null);
  const publish = usePublishVersion();
  const discard = useDiscardVersion();

  useStreamEvent("knowledge.progress", (data) => {
    if (started !== null && data.version_id === started.versionId) {
      void queryClient.refetchQueries({ queryKey: queryKeys.knowledge.version(started.versionId), exact: true }, { cancelRefetch: false });
    }
  });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const upload = await onSubmit();
    if (upload !== null) {
      setStarted(upload);
    }
  }

  function publishNow(current: VersionView) {
    publish.mutate({ versionId: current.id, version: current.version }, { onSuccess: setPublished });
  }

  function discardUpload(current: VersionView) {
    discard.mutate(
      { versionId: current.id },
      {
        onSuccess: () => {
          setStarted(null);
          publish.reset();
        },
      },
    );
  }

  if (started === null) {
    return (
      <Drawer
        eyebrow={eyebrow}
        title={title}
        description={description}
        onClose={onClose}
        returnFocus={returnFocus}
        onSubmit={(event) => void submit(event)}
        holdsInput
        footer={
          <>
            {alert && <FailureAlert title={alert.title} detail={alert.detail} />}
            <div className="flex justify-end gap-3">
              <Button type="button" variant="secondary" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" disabled={saving} data-testid="upload-submit">
                {saving && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                {saving ? "Uploading…" : "Upload"}
              </Button>
            </div>
          </>
        }
      >
        {fields}
      </Drawer>
    );
  }

  // What the pipeline shows has had its dwell; the buttons follow it, not the latest answer.
  const shownStatus = step?.snapshot.status ?? "queued";
  const current = version.data;
  const ready = current !== undefined && shownStatus === "indexed" && current.ingestStatus === "indexed";
  const failed = current !== undefined && shownStatus === "failed";
  const documentHref = `/app/knowledge/${started.documentId}?version=${started.versionId}`;
  const problem = publish.error ?? discard.error;

  return (
    <Drawer
      eyebrow={started.title}
      title={title}
      description={published ? "Published." : isFinished(shownStatus) ? "The file has been read." : "The file is being read into passages for search."}
      onClose={onClose}
      returnFocus={returnFocus}
      footer={
        <>
          {problem && <FailureAlert {...describeFailure(problem)} />}
          <div className="flex flex-wrap justify-end gap-3">
            <Button type="button" variant="secondary" onClick={onClose}>
              Close
            </Button>
            {failed && current && (
              <Button type="button" variant="secondary" disabled={discard.isPending} onClick={() => discardUpload(current)}>
                {discard.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                Discard and choose another file
              </Button>
            )}
            {(ready || published) && (
              <Button asChild variant={published ? "primary" : "secondary"}>
                <Link href={documentHref} onClick={onClose}>
                  Open the document
                </Link>
              </Button>
            )}
            {ready && current && !published && (
              <Button type="button" disabled={publish.isPending} onClick={() => publishNow(current)} data-testid="publish-upload">
                {publish.isPending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
                {publish.isPending ? "Publishing…" : "Publish"}
              </Button>
            )}
          </div>
        </>
      }
    >
      <div className="flex flex-col gap-5">
        {step === null ? (
          <p role="status" className="flex items-center gap-2 text-md text-fg-muted">
            <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
            Starting to read the file…
          </p>
        ) : (
          <PipelineViz step={step} label={`Reading ${started.title}`} />
        )}
        {ready && current && !published && (
          <p className="text-md text-fg-muted">
            {current.effectiveFrom > today
              ? `Publishing schedules it: everyone it is for can read it now, and it takes effect on ${formatLongDate(current.effectiveFrom)}.`
              : `Publishing puts it in force from ${formatLongDate(current.effectiveFrom)}, for everyone it is for.`}
          </p>
        )}
        {!isFinished(shownStatus) && <p className="text-sm text-fg-muted">Reading goes on if you close this; the library shows when it is ready.</p>}
        {published && <PublishedNote version={published} />}
      </div>
    </Drawer>
  );
}

/** Where a version stands once published: in force now, or scheduled for its date. */
function PublishedNote({ version }: { version: VersionView }) {
  return (
    <p role="status" className="flex flex-wrap items-center gap-2 text-md text-fg" data-testid="published-note">
      {version.scheduled ? (
        <Badge tone="upcoming">
          <CalendarClock aria-hidden />
          Scheduled
        </Badge>
      ) : (
        <Badge tone="success">
          <CircleCheck aria-hidden />
          In force
        </Badge>
      )}
      {version.scheduled
        ? `v${version.number} is published and takes effect on ${formatLongDate(version.effectiveFrom)}. Until then, search answers from the version in force.`
        : `v${version.number} is published and in force from ${formatLongDate(version.effectiveFrom)}.`}
    </p>
  );
}
