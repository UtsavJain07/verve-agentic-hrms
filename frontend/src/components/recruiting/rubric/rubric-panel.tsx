"use client";

import { useRef, useState, type ReactNode, type RefObject } from "react";
import { useParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CopyPlus, LoaderCircle, PenLine, Sparkles } from "lucide-react";
import { toast } from "sonner";

import { FailureAlert } from "@/components/performance/failure-alert";
import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatCompanyTime } from "@/lib/people/timeline";
import { describeFailure } from "@/lib/problem-messages";
import {
  RUBRIC_STATUS_LABELS,
  RUBRIC_STATUS_TONES,
  criteriaSummary,
  emptyRubricForm,
  revisionLabel,
  rubricFormFor,
  rubricStage,
  withRubric,
  type Rubric,
  type RubricFormValues,
  type RubricRevision,
  type RubricView,
} from "@/lib/recruiting/rubric";
import { can } from "@/lib/session/viewer";

import { RubricCriteria } from "./rubric-criteria";
import { RubricEditor, type RubricRequests } from "./rubric-editor";
import { RubricSkeleton } from "./rubric-skeleton";
import { draftRubric, rubricOptions, saveRubric, submitRubric } from "./rubric-requests";

/** A rubric being written that the API does not have yet: by hand, or as a new revision of the approved one. */
interface Unsaved {
  initial: RubricFormValues;
  /** Where it came from, for the heading. */
  origin: "hand" | "revision";
}

/** The rubric page's content, for the job in the address. */
export function RubricPanel() {
  const { id } = useParams<{ id: string }>();
  const rubric = useQuery(rubricOptions(id));

  if (rubric.isPending) {
    return <RubricSkeleton />;
  }
  if (rubric.isError) {
    return <InlineProblem error={rubric.error} onRetry={() => void rubric.refetch()} />;
  }
  return <RubricFor jobId={id} view={rubric.data} onStale={() => void rubric.refetch()} />;
}

interface RubricForProps {
  jobId: string;
  view: RubricView;
  onStale: () => void;
}

/**
 * Where the job's rubric stands, and what the viewer can do there: HR and
 * admins draft, edit and send it for approval; hiring managers read it.
 */
function RubricFor({ jobId, view, onStale }: RubricForProps) {
  const queryClient = useQueryClient();
  const canManage = can(useViewer(), "recruiting.manage");
  const [unsaved, setUnsaved] = useState<Unsaved | null>(null);
  const [drafting, setDrafting] = useState(false);
  const [draftProblem, setDraftProblem] = useState<{ title: string; detail: string } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const stage = rubricStage(view);

  function keep(record: Rubric) {
    queryClient.setQueryData(rubricOptions(jobId).queryKey, (current) => withRubric(current ?? view, record));
  }

  const requests: RubricRequests = {
    save: (rubric, body) => saveRubric(jobId, rubric, body),
    submit: submitRubric,
  };

  async function draftWithAi() {
    setDraftProblem(null);
    setDrafting(true);
    try {
      const record = await draftRubric(jobId);
      setUnsaved(null);
      keep(record);
      toast.success(`Drafted ${record.criteria.length} criteria from the job description`, { description: "Check them, adjust the weights, then save." });
      requestAnimationFrame(() => heading.current?.focus());
    } catch (error) {
      setDraftProblem(describeFailure(error));
      onStale();
    } finally {
      setDrafting(false);
    }
  }

  function submitted(record: Rubric) {
    keep(record);
    toast.success("Sent for approval", { description: "Another HR person decides it in their Approvals inbox." });
    requestAnimationFrame(() => heading.current?.focus());
  }

  const draftActions = canManage && (
    <DraftActions
      drafting={drafting}
      onDraft={() => void draftWithAi()}
      onWrite={() => setUnsaved({ initial: emptyRubricForm(), origin: "hand" })}
      onRevise={stage.kind === "approved" ? () => setUnsaved({ initial: rubricFormFor(stage.rubric.criteria), origin: "revision" }) : undefined}
    />
  );

  return (
    <div className="flex flex-col gap-6" data-testid="rubric-panel">
      {unsaved && canManage && (stage.kind === "none" || stage.kind === "approved") ? (
        <section aria-labelledby="rubric-heading" className="flex flex-col gap-4">
          <RubricHeading headingRef={heading} title={unsaved.origin === "revision" ? "A new revision" : "A new rubric"}>
            <Badge tone="neutral">Not saved yet</Badge>
          </RubricHeading>
          <RubricEditor
            rubric={null}
            initial={unsaved.initial}
            requests={requests}
            onSaved={(record) => {
              setUnsaved(null);
              keep(record);
            }}
            onSubmitted={submitted}
            onStale={onStale}
            onDiscard={() => setUnsaved(null)}
          />
        </section>
      ) : (
        <CurrentRevision stage={stage} headingRef={heading} canManage={canManage} requests={requests} onSaved={keep} onSubmitted={submitted} onStale={onStale}>
          {draftActions}
        </CurrentRevision>
      )}
      {draftProblem && <FailureAlert title={draftProblem.title} detail={draftProblem.detail} />}
      {stage.kind === "draft" && view.approved && <ApprovedNote rubric={view.approved} />}
      <History revisions={view.history} shownId={unsaved ? null : (view.open?.id ?? view.approved?.id ?? null)} />
    </div>
  );
}

interface CurrentRevisionProps {
  stage: ReturnType<typeof rubricStage>;
  headingRef: RefObject<HTMLHeadingElement | null>;
  canManage: boolean;
  requests: RubricRequests;
  onSaved: (rubric: Rubric) => void;
  onSubmitted: (rubric: Rubric) => void;
  onStale: () => void;
  /** The buttons that start a rubric, for HR and admins. */
  children: ReactNode;
}

/** The revision that matters now: the open draft (to edit), the one waiting for approval, or the approved one. */
function CurrentRevision({ stage, headingRef, canManage, requests, onSaved, onSubmitted, onStale, children }: CurrentRevisionProps) {
  switch (stage.kind) {
    case "none":
      return (
        <section aria-labelledby="rubric-heading" className="flex flex-col gap-4 rounded-card border border-dashed border-grout-strong p-6" data-testid="rubric-empty">
          <RubricHeading headingRef={headingRef} title="No rubric yet" />
          <p className="max-w-prose text-md text-fg-muted">
            {stage.lastRejected ? `${revisionLabel(stage.lastRejected.revision)} was rejected. ` : ""}A rubric is what screening looks for: four to eight criteria, with
            weights that add up to 100. Screening starts once another HR person approves it.
          </p>
          {canManage ? children : <p className="text-md text-fg-muted">HR writes the rubric for this job.</p>}
        </section>
      );
    case "draft":
      return (
        <section aria-labelledby="rubric-heading" className="flex flex-col gap-4">
          <RubricHeading headingRef={headingRef} title={revisionLabel(stage.rubric.revision)}>
            <StatusBadges rubric={stage.rubric} />
          </RubricHeading>
          <AuthorLine rubric={stage.rubric} />
          {canManage ? (
            <RubricEditor
              key={`${stage.rubric.id}-${stage.rubric.version}`}
              rubric={stage.rubric}
              initial={rubricFormFor(stage.rubric.criteria)}
              requests={requests}
              onSaved={onSaved}
              onSubmitted={onSubmitted}
              onStale={onStale}
            />
          ) : (
            <RubricCriteria criteria={stage.rubric.criteria} />
          )}
        </section>
      );
    case "pending":
      return (
        <section aria-labelledby="rubric-heading" className="flex flex-col gap-4">
          <RubricHeading headingRef={headingRef} title={revisionLabel(stage.rubric.revision)}>
            <StatusBadges rubric={stage.rubric} />
          </RubricHeading>
          <p className="max-w-prose text-md text-fg-muted">
            Sent for approval{stage.rubric.submitted_at ? ` ${formatCompanyTime(stage.rubric.submitted_at)}` : ""}. Another HR person decides it in their Approvals
            inbox; nobody approves their own.
          </p>
          <RubricCriteria criteria={stage.rubric.criteria} />
        </section>
      );
    case "approved":
      return (
        <section aria-labelledby="rubric-heading" className="flex flex-col gap-4">
          <RubricHeading headingRef={headingRef} title={revisionLabel(stage.rubric.revision)}>
            <StatusBadges rubric={stage.rubric} />
          </RubricHeading>
          <p className="max-w-prose text-md text-fg-muted">
            {stage.rubric.decided_by ? `Approved by ${stage.rubric.decided_by.name}` : "Approved"}
            {stage.rubric.decided_at ? ` ${formatCompanyTime(stage.rubric.decided_at)}` : ""}. Screening uses it; an approved revision never changes, so changes
            start a new revision.
          </p>
          <RubricCriteria criteria={stage.rubric.criteria} />
          {canManage && children}
        </section>
      );
  }
}

function RubricHeading({ title, headingRef, children }: { title: string; headingRef: RefObject<HTMLHeadingElement | null>; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <h2 id="rubric-heading" ref={headingRef} tabIndex={-1} className="text-2xl text-fg">
        {title}
      </h2>
      {children}
    </div>
  );
}

function StatusBadges({ rubric }: { rubric: Rubric }) {
  return (
    <>
      <Badge tone={RUBRIC_STATUS_TONES[rubric.status]} data-testid="rubric-status">
        {RUBRIC_STATUS_LABELS[rubric.status]}
      </Badge>
      {rubric.drafted_by_ai && (
        <Badge tone="ai">
          <Sparkles aria-hidden />
          Drafted with AI
        </Badge>
      )}
      <span className="text-sm text-fg-muted">{criteriaSummary(rubric.criteria)}</span>
    </>
  );
}

function AuthorLine({ rubric }: { rubric: Rubric }) {
  return (
    <p className="text-md text-fg-muted">
      {rubric.drafted_by_ai ? "Drafted from the job description for" : "Written by"} {rubric.created_by.name}. Edit it, then send it for approval.
    </p>
  );
}

interface DraftActionsProps {
  drafting: boolean;
  onDraft: () => void;
  onWrite: () => void;
  /** Starts a new revision from the approved one; absent when there is none. */
  onRevise?: () => void;
}

/** The ways to start a rubric: drafted with AI from the job description, by hand, or from the approved revision. */
function DraftActions({ drafting, onDraft, onWrite, onRevise }: DraftActionsProps) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      {onRevise && (
        <Button type="button" variant="secondary" disabled={drafting} onClick={onRevise}>
          <CopyPlus aria-hidden />
          Start a new revision
        </Button>
      )}
      <Button type="button" variant={onRevise ? "secondary" : "primary"} disabled={drafting} onClick={onDraft}>
        {drafting ? <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" /> : <Sparkles aria-hidden />}
        {drafting ? "Drafting from the job description…" : "Draft with AI"}
      </Button>
      {!onRevise && (
        <Button type="button" variant="secondary" disabled={drafting} onClick={onWrite}>
          <PenLine aria-hidden />
          Write by hand
        </Button>
      )}
      <p role="status" className="sr-only">
        {drafting ? "Drafting a rubric from the job description" : ""}
      </p>
    </div>
  );
}

/** While a new revision is a draft, the approved one stays in use. */
function ApprovedNote({ rubric }: { rubric: Rubric }) {
  return (
    <p className="rounded-tile border border-grout bg-surface-2/60 px-4 py-3 text-md text-fg-muted">
      {revisionLabel(rubric.revision)} stays in use for screening until this one is approved.
    </p>
  );
}

/** Earlier revisions, newest first, behind a disclosure. */
function History({ revisions, shownId }: { revisions: readonly RubricRevision[]; shownId: string | null }) {
  const earlier = revisions.filter((revision) => revision.id !== shownId);
  if (earlier.length === 0) {
    return null;
  }
  return (
    <details className="rounded-tile border border-grout px-4 py-3" data-testid="rubric-history">
      <summary className="cursor-pointer text-md text-fg-muted hover:text-fg">
        Other revisions ({earlier.length})
      </summary>
      <ul className="mt-3 flex flex-col gap-2">
        {earlier.map((revision) => (
          <li key={revision.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-md text-fg">
            <span>{revisionLabel(revision.revision)}</span>
            <Badge tone={RUBRIC_STATUS_TONES[revision.status]}>{RUBRIC_STATUS_LABELS[revision.status]}</Badge>
            <span className="text-sm text-fg-muted">
              {revision.drafted_by_ai ? "Drafted with AI" : "Written by hand"}, {formatCompanyTime(revision.created_at)}
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}
