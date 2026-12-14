"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";
import dynamic from "next/dynamic";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";

import { PipelineViz } from "@/components/knowledge/pipeline/pipeline-viz";
import { useStageQueue } from "@/components/knowledge/pipeline/use-stage-queue";
import { InlineProblem } from "@/components/feedback/inline-problem";
import { prefersReducedMotion } from "@/components/motion/reduced-motion";
import { useViewer } from "@/components/session/viewer-provider";
import { citedExcerpt, citedRange } from "@/lib/knowledge/highlight";
import { toChunkViews } from "@/lib/knowledge/mappers";
import { parsePassageParams, type PassageParams } from "@/lib/knowledge/passage-url";
import { isFinished, snapshotOf } from "@/lib/knowledge/pipeline";
import { documentOptions, versionChunksOptions, versionContentOptions, versionOptions } from "@/lib/knowledge/queries";
import type { DocumentView, IngestStatus, VersionSummaryView, VersionView } from "@/lib/knowledge/types";
import { versionToShow } from "@/lib/knowledge/versions";
import { can } from "@/lib/session/viewer";
import { useApiClock } from "@/lib/time/queries";

import { DocumentBody } from "./document-body";
import { OverlayToggle } from "./overlay-toggle";
import { ViewerActions } from "./viewer-actions";
import { ViewerHeader } from "./viewer-header";
import { ViewerSkeleton } from "./viewer-skeleton";

/* The drawers load the first time they open. */
const AskDrawer = dynamic(() => import("../library/ask-drawer"), { ssr: false });
const UploadDrawer = dynamic(() => import("../upload/upload-drawer"), { ssr: false });

type OpenDrawer = "ask" | "upload" | null;

/** Whether a version's text can be read: its file has been parsed, even when a later stage failed. */
function hasText(version: VersionView): boolean {
  const status: IngestStatus = version.ingestStatus;
  return status === "chunking" || status === "embedding" || status === "indexed" || (status === "failed" && (version.counts.blocks ?? 0) > 0);
}

/** Whether a version's passages exist: its text has been cut. */
function hasPassages(version: VersionView): boolean {
  const status: IngestStatus = version.ingestStatus;
  return status === "embedding" || status === "indexed" || (status === "failed" && (version.counts.chunks ?? 0) > 0);
}

/**
 * A policy's page: the version the address names (or the one in force),
 * its text laid out as written, the passages search cuts it into on
 * request, and the cited span of an answer's link, marked, scrolled to and
 * focused.
 */
export function PolicyViewer() {
  const { id } = useParams<{ id: string }>();
  const passage = parsePassageParams(useSearchParams());
  const viewer = useViewer();
  const manages = can(viewer, "knowledge.manage");
  const policy = useQuery(documentOptions(id));
  const clock = useApiClock();
  // The overlay stays on across the version chips.
  const [overlay, setOverlay] = useState(false);

  if (policy.isPending || clock.isPending) {
    return <ViewerSkeleton />;
  }
  if (policy.isError) {
    return <InlineProblem error={policy.error} onRetry={() => void policy.refetch()} />;
  }
  if (clock.isError) {
    return <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />;
  }
  const shown = versionToShow(policy.data.versions, passage.versionId);
  if (shown === null) {
    return (
      <p className="rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted" data-testid="no-version">
        No version of this policy can be read yet.
      </p>
    );
  }
  return (
    <PolicyVersion
      key={shown.id}
      policy={policy.data}
      shown={shown}
      passage={passage}
      manages={manages}
      today={clock.data.today}
      overlay={overlay}
      onOverlay={() => setOverlay((on) => !on)}
    />
  );
}

interface PolicyVersionProps {
  policy: DocumentView;
  shown: VersionSummaryView;
  passage: PassageParams;
  manages: boolean;
  today: string;
  overlay: boolean;
  onOverlay: () => void;
}

function PolicyVersion({ policy, shown, passage, manages, today, overlay, onOverlay }: PolicyVersionProps) {
  const version = useQuery(versionOptions(shown.id));
  const full = version.data;
  const content = useQuery({ ...versionContentOptions(shown.id), enabled: full !== undefined && hasText(full) });
  // The address names this version: its passage and span apply. One for another version falls back to this one, unmarked.
  const addressed = passage.versionId === shown.id;
  const missing = passage.versionId !== null && !addressed;
  const wantsChunk = addressed && passage.chunkId !== null && passage.highlight === null;
  const chunks = useQuery({ ...versionChunksOptions(shown.id), enabled: full !== undefined && hasPassages(full) && (overlay || wantsChunk) });
  const step = useStageQueue(full !== undefined && shown.status === "draft" ? snapshotOf(full) : null);

  const [open, setOpen] = useState<OpenDrawer>(null);
  const opener = useRef<HTMLElement | null>(null);
  const citedId = useId();
  // The cited span last scrolled to and focused, and the one there was when a drawer opened.
  const shownOnce = useRef<string | null>(null);
  const shownAtOpen = useRef<string | null>(null);
  // An answer's source link closes the ask drawer: focus then stays on the passage it cites. Closed any other way, it goes back to the button.
  const [askReturn] = useState<RefObject<HTMLElement | null>>(() => ({
    get current() {
      const moved = shownOnce.current !== shownAtOpen.current;
      return (moved ? window.document.getElementById(citedId) : null) ?? opener.current;
    },
  }));
  // The new version's drawer goes back to "Upload a new version", which leaves while the draft waits and comes back once it is published.
  const uploadId = `${citedId}-upload`;
  const [uploadReturn] = useState<RefObject<HTMLElement | null>>(() => ({
    get current() {
      return opener.current?.isConnected ? opener.current : window.document.getElementById(uploadId);
    },
  }));

  const text = content.data?.text ?? "";
  const chunkViews = chunks.data && content.data ? toChunkViews(chunks.data, text) : null;
  const cited = addressed && content.data ? citedRange(passage, text, chunkViews) : null;
  const citedKey = cited === null ? null : `${shown.id}:${cited.start}-${cited.end}`;
  const drawerOpen = open !== null;

  useEffect(() => {
    // Once per cited span, and only with no drawer over the page (its focus trap would take focus back).
    if (citedKey === null || drawerOpen || shownOnce.current === citedKey) {
      return;
    }
    const mark = window.document.getElementById(citedId);
    if (mark === null) {
      return;
    }
    shownOnce.current = citedKey;
    mark.focus({ preventScroll: true });
    mark.scrollIntoView({ block: "center", behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }, [citedKey, drawerOpen, citedId]);

  function openDrawer(drawer: OpenDrawer) {
    opener.current = window.document.activeElement instanceof HTMLElement ? window.document.activeElement : null;
    shownAtOpen.current = shownOnce.current;
    setOpen(drawer);
  }

  if (version.isPending) {
    return <ViewerSkeleton />;
  }
  if (version.isError) {
    return <InlineProblem error={version.error} onRetry={() => void version.refetch()} />;
  }
  const current = version.data;
  const reading = shown.status === "draft" && step !== null && !(isFinished(step.snapshot.status) && isFinished(current.ingestStatus));

  return (
    <div className="flex flex-col gap-8">
      <ViewerHeader
        document={policy}
        version={current}
        manages={manages}
        actions={
          <ViewerActions
            policy={policy}
            version={current}
            manages={manages}
            today={today}
            onAsk={() => openDrawer("ask")}
            onUpload={() => openDrawer("upload")}
            uploadId={uploadId}
          />
        }
      />

      {missing && (
        <p className="flex items-start gap-2 rounded-tile border border-grout-strong bg-surface-2 px-4 py-3 text-md text-fg-muted" data-testid="version-missing">
          <Info aria-hidden className="mt-1 size-4 shrink-0" />
          The version that link names is not one you can read, so the page shows version {current.number} instead.
        </p>
      )}

      <p aria-live="polite" className="sr-only" data-testid="cited-announcement">
        {cited !== null && content.data ? `Cited passage: ${citedExcerpt(text, cited)}` : ""}
      </p>

      {reading && step !== null ? (
        <PipelineViz step={step} label={`Reading version ${current.number}`} />
      ) : content.isError ? (
        <InlineProblem error={content.error} onRetry={() => void content.refetch()} />
      ) : !hasText(current) ? null : content.isPending ? (
        <ViewerSkeleton />
      ) : (
        <section aria-label="The policy's text" className="flex flex-col gap-4">
          {hasPassages(current) && (
            <OverlayToggle
              on={overlay}
              onToggle={onOverlay}
              passages={chunkViews === null ? null : { total: chunkViews.length, embedded: current.embeddedCount }}
              loading={chunks.isFetching}
            />
          )}
          {chunks.isError && overlay && <InlineProblem error={chunks.error} onRetry={() => void chunks.refetch()} />}
          <DocumentBody
            content={content.data}
            chunks={overlay ? chunkViews : null}
            highlight={cited}
            citedId={citedId}
            className="rounded-card border border-grout bg-surface-1 p-5 sm:p-8"
          />
        </section>
      )}

      {open === "ask" && <AskDrawer document={{ id: policy.id, title: current.title }} onClose={() => setOpen(null)} returnFocus={askReturn} />}
      {open === "upload" && <UploadDrawer target={{ kind: "version", document: policy }} today={today} onClose={() => setOpen(null)} returnFocus={uploadReturn} />}
    </div>
  );
}
