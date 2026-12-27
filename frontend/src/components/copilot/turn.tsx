"use client";

import { useEffect, useId, useState, type ReactNode } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, CircleAlert, FileSearch, LoaderCircle } from "lucide-react";

import { queryKeys } from "@/lib/api/query-keys";
import { withStatus } from "@/lib/copilot/approval";
import { actionArgs } from "@/lib/copilot/edit-form";
import type { ActionCard, RunOutcome, RunStatus } from "@/lib/copilot/events";
import { OUTCOME_TEXT } from "@/lib/copilot/format";
import { withoutMarkers } from "@/lib/copilot/markdown";
import { runOptions } from "@/lib/copilot/queries";
import { isFinished, type TurnStatus } from "@/lib/copilot/reducer";
import { reconnectRun, type RunView } from "@/lib/copilot/run-sessions";
import { renderMarkdown } from "@/lib/markdown/render";

import { Announcer } from "./announcer";
import { ApprovalCard } from "./approval-card";
import { ChartCards } from "./chart-card";
import { RunFeedbackPrompt } from "./feedback";
import { GuardBadges } from "./guard-badges";
import { InterruptedCard } from "./interrupted-card";
import { MiniGraphSlot } from "./mini-graph-slot";
import { PartialNotice } from "./partial-notice";
import { PausedCard } from "./paused-card";
import { QueueNotice } from "./queue-notice";
import { ReconnectingBanner } from "./reconnecting-banner";
import { StreamingMarkdown } from "./streaming-markdown";
import { ToolChips } from "./tool-chip";

/** Where a run's Inspector lives. */
export function runHref(runId: string): string {
  return `/app/vera/runs/${runId}`;
}

interface TurnFrameProps {
  question: string;
  status: string;
  children: ReactNode;
  footer?: ReactNode;
}

/** A question and what came of it: the frame every turn shares. */
function TurnFrame({ question, status, children, footer }: TurnFrameProps) {
  const questionId = useId();
  return (
    <article aria-labelledby={questionId} data-testid="vera-turn" data-status={status} className="flex flex-col gap-4">
      <header className="flex flex-col gap-1">
        <p className="eyebrow">You asked</p>
        <h3 id={questionId} className="text-lg text-fg [overflow-wrap:anywhere]">
          {question}
        </h3>
      </header>
      {children}
      {footer && <footer className="flex flex-wrap items-center justify-between gap-3">{footer}</footer>}
    </article>
  );
}

function InspectLink({ runId }: { runId: string }) {
  return (
    <Link
      href={runHref(runId)}
      data-testid="inspect-run"
      className="inline-flex items-center gap-1.5 text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline"
    >
      <FileSearch aria-hidden className="size-4" />
      Inspect this run
    </Link>
  );
}

/** A line of the turn's state, in the muted voice: stopped, failed, gone. */
function TurnNote({ tone, children, testId }: { tone: "muted" | "danger"; children: ReactNode; testId: string }) {
  const Icon = tone === "danger" ? CircleAlert : Ban;
  return (
    <p data-testid={testId} className="flex items-start gap-2 text-md text-fg-muted">
      <Icon aria-hidden className={tone === "danger" ? "mt-0.5 size-4 shrink-0 text-vermilion" : "mt-0.5 size-4 shrink-0"} />
      <span>{children}</span>
    </p>
  );
}

interface LiveTurnProps {
  runId: string;
  question: string;
  /** Where the run stands: from its events, or from the conversation until they arrive. */
  status: TurnStatus;
  view: RunView;
  /** The asker sent it here, just now. */
  fresh: boolean;
}

/**
 * The conversation's latest turn, read live from its run: the queue, the
 * steps, the tools Vera used, the answer sentence by sentence, what the
 * safety checks did, a proposal waiting for approval, and how it ended. A reload reads the same events
 * again from the first, so it comes back exactly as it was.
 */
export function LiveTurn({ runId, question, status, view, fresh }: LiveTurnProps) {
  const { turn, stream, missing } = view;
  const finished = isFinished(turn.status);
  const running = turn.status === "running" || turn.status === "queued" || turn.status === "pending";
  const queryClient = useQueryClient();
  const [recheck, setRecheck] = useState(false);
  const hasActions = turn.actions.length > 0;

  // Where each change stands once the asker decided, or the run ended: rejected, expired and cancelled come from the run itself.
  const run = useQuery({ ...runOptions(runId), enabled: hasActions && (turn.status !== "waiting_approval" || recheck) });
  useEffect(() => {
    if (hasActions && finished) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.copilot.run(runId) });
    }
  }, [finished, hasActions, queryClient, runId]);

  const cards: ActionCard[] = withStatus(turn.actions, turn.executed, run.data?.actions);
  const thinking = running && turn.sentences.length === 0 && !hasActions && turn.status !== "pending" && turn.status !== "queued";

  return (
    <TurnFrame
      question={question}
      status={status}
      footer={
        finished || hasActions ? (
          <>
            {turn.status === "completed" ? <RunFeedbackPrompt runId={runId} initial={turn.feedback} /> : <span />}
            <InspectLink runId={runId} />
          </>
        ) : undefined
      }
    >
      <QueueNotice queue={turn.status === "queued" ? turn.queue : null} />
      <ReconnectingBanner stream={stream} />
      {turn.events.length > 0 && <MiniGraphSlot events={turn.events} />}
      {turn.tools.length > 0 && <ToolChips calls={turn.tools} />}
      <div data-testid="vera-reply" aria-busy={running} className="flex flex-col gap-4">
        {thinking && (
          <p className="flex items-center gap-2 text-md text-fg-muted">
            <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
            Vera is working on it…
          </p>
        )}
        {turn.charts.length > 0 && <ChartCards charts={turn.charts} />}
        <StreamingMarkdown sentences={turn.sentences} sources={turn.sources} streaming={turn.status === "running"} />
        <GuardBadges flags={turn.flags} />
        {turn.degraded && <PausedCard links={turn.degraded.links} />}
        {hasActions && (
          <ApprovalCard
            runId={runId}
            cards={cards}
            waiting={turn.status === "waiting_approval"}
            argsOf={(card) => actionArgs(card, turn.actions, turn.tools)}
            onDecided={() => setRecheck(false)}
            onStale={() => {
              setRecheck(true);
              void run.refetch();
            }}
          />
        )}
        <PartialNotice notices={turn.notices} />
        {turn.status === "failed" && (
          <TurnNote tone="danger" testId="vera-failed">
            {turn.failure?.message ?? "Vera could not finish this answer."} Nothing was changed.
          </TurnNote>
        )}
        {turn.status === "cancelled" && (
          <TurnNote tone="muted" testId="vera-stopped">
            Stopped. Nothing after this point was done.
          </TurnNote>
        )}
        {missing && (
          <TurnNote tone="muted" testId="vera-missing">
            This answer is no longer available.
          </TurnNote>
        )}
        {turn.status === "interrupted" && <InterruptedCard runId={runId} onResumed={() => reconnectRun(runId)} />}
      </div>
      <Announcer sentences={turn.sentences} status={turn.status} fresh={fresh} />
    </TurnFrame>
  );
}

interface StoredTurnProps {
  runId: string;
  question: string;
  /** Vera's reply as the conversation keeps it; null when there was none. */
  answer: string | null;
  status: RunStatus;
  outcome: RunOutcome | null;
}

/** An earlier turn of the conversation, as it was kept: the question, the reply's text and how it ended. */
export function StoredTurn({ runId, question, answer, status, outcome }: StoredTurnProps) {
  const ending = outcome ? OUTCOME_TEXT[outcome] : status === "cancelled" ? "Stopped" : status === "failed" ? "Could not finish" : null;
  return (
    <TurnFrame
      question={question}
      status={status}
      footer={
        <>
          <span className="text-sm text-fg-muted">{ending}</span>
          <InspectLink runId={runId} />
        </>
      }
    >
      {answer ? (
        <div className="space-y-3 text-base break-words text-fg">{renderMarkdown(withoutMarkers(answer))}</div>
      ) : (
        <TurnNote tone="muted" testId="vera-no-reply">
          No reply was kept for this question.
        </TurnNote>
      )}
    </TurnFrame>
  );
}

/** The question on its way, before the run that answers it exists. */
export function PendingTurn({ question }: { question: string }) {
  return (
    <TurnFrame question={question} status="sending">
      <p className="flex items-center gap-2 text-md text-fg-muted">
        <LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none" />
        Sending…
      </p>
    </TurnFrame>
  );
}
