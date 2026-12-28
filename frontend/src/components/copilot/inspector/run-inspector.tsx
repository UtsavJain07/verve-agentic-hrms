"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, FlaskConical, MessageSquareText, ThumbsDown, ThumbsUp } from "lucide-react";

import { RiskChip } from "@/components/approvals/agent-action-brief";
import AgentGraph from "@/components/copilot/graph/agent-graph";
import { InlineProblem } from "@/components/feedback/inline-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { problemStatus } from "@/lib/api/request";
import type { CopilotActionCard, CopilotRunDetail } from "@/lib/api/types";
import { conversationHref } from "@/lib/approvals/subjects";
import { formatEventTime } from "@/lib/audit/format";
import { graphSize, type RunEvent } from "@/lib/copilot/graph";
import { flagsOf, type GuardFlag } from "@/lib/copilot/guard";
import {
  ACTION_STATUS_LABELS,
  OUTCOME_TONES,
  ROUTE_LABELS,
  actionResultText,
  budgetText,
  formatDuration,
  timelineOf,
  toolCallsOf,
  type Tone,
} from "@/lib/copilot/inspector";
import { cn } from "@/lib/utils";

import { CheckpointList } from "./checkpoint-list";
import { InspectorSkeleton } from "./inspector-skeleton";
import { runDetailOptions } from "./queries";
import { ReplayControls, useReplay } from "./replay-controls";
import { GuardCountBadge, OutcomeBadge, RunStatusBadge } from "./run-badges";
import { StepList } from "./step-detail";
import { PauseNotes, Timeline } from "./timeline";
import { TraceLink } from "./trace-link";
import { useRunEvents, type EventsState } from "./use-run-events";

/**
 * The Run Inspector: one run of Vera's, step by step. The header says how it
 * went and what it spent; the graph, the timeline and the replay come from
 * the run's events; the steps, actions and checkpoints from the run itself.
 */
export function RunInspector({ id }: { id: string }) {
  const run = useQuery(runDetailOptions(id));
  if (run.isPending) {
    return <InspectorSkeleton />;
  }
  if (run.isError) {
    const status = problemStatus(run.error);
    return status === 404 || status === 422 ? <NoSuchRun /> : <InlineProblem error={run.error} onRetry={() => void run.refetch()} />;
  }
  // Keyed by run: a replay opens a new run on this page, and its events start from nothing.
  return <InspectorBody key={run.data.id} run={run.data} />;
}

function InspectorBody({ run }: { run: CopilotRunDetail }) {
  const { events, state } = useRunEvents(run.id);
  const replay = useReplay(events);
  const timeline = timelineOf(events);
  const toolCalls = toolCallsOf(events);
  const flags = flagsOf(events);
  const actions = run.actions ?? [];

  return (
    <div className="flex flex-col gap-10" data-testid="run-inspector" data-run-id={run.id} data-status={run.status}>
      <RunHeader run={run} flags={flags} />

      <Section id="run-graph" title="Graph" aside={<EventsNote state={state} />}>
        <GraphFrame run={run} events={replay.shown} />
        <ReplayControls replay={replay} />
      </Section>

      <Section id="run-timeline" title="Timeline">
        <Timeline timeline={timeline} flags={flags} />
        <PauseNotes breaks={timeline.breaks} />
      </Section>

      <Section id="run-steps" title="Steps">
        <StepList steps={run.steps ?? []} toolCalls={toolCalls} flags={flags} />
      </Section>

      {actions.length > 0 && (
        <Section id="run-actions" title="What it proposed">
          <ActionList actions={actions} />
        </Section>
      )}

      <Section id="run-checkpoints" title="Checkpoints">
        <CheckpointList runId={run.id} checkpoints={run.checkpoints ?? []} />
      </Section>
    </div>
  );
}

function Section({ id, title, aside, children }: { id: string; title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-4">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 id={id} className="text-xl text-fg">
          {title}
        </h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

/* Header */

function RunHeader({ run, flags }: { run: CopilotRunDetail; flags: readonly GuardFlag[] }) {
  const budget = budgetText(run.usage);
  const route = run.route;
  return (
    <header className="flex flex-col gap-5 rounded-card border border-grout bg-surface-1 p-5" data-testid="run-header">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <blockquote className="max-w-prose text-xl text-fg" data-testid="run-message">
          &ldquo;{run.message}&rdquo;
        </blockquote>
        <div className="flex flex-wrap items-center gap-2">
          <RunStatusBadge status={run.status} />
          {run.outcome && <OutcomeBadge outcome={run.outcome} />}
          <GuardCountBadge flags={flags} />
          {run.sandbox_of && (
            <Badge tone="ai">
              <FlaskConical aria-hidden />
              Replay
            </Badge>
          )}
        </div>
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 md:grid-cols-3 xl:grid-cols-6">
        <Fact term="Route">
          {route ? ROUTE_LABELS[route.route] : "Not routed"}
          {route && (route.specialists ?? []).length > 0 && <span className="block text-sm text-fg-muted">{route.specialists!.join(", ")}</span>}
        </Fact>
        <Fact term="Model calls">{budget.calls}</Fact>
        <Fact term="Tokens">{budget.tokens}</Fact>
        <Fact term="Active time">{formatDuration(run.usage.active_ms)}</Fact>
        <Fact term="Started">
          <time dateTime={run.started_at ?? run.queued_at}>{formatEventTime(run.started_at ?? run.queued_at)}</time>
        </Fact>
        <Fact term="Feedback">
          <FeedbackText feedback={run.feedback ?? null} />
        </Fact>
      </dl>
      {route?.intent && <p className="text-md text-fg-muted">Understood as: {route.intent}</p>}
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <Link href={conversationHref(run.thread_id)} className="inline-flex items-center gap-1.5 py-1 text-md text-terracotta underline-offset-4 hover:underline">
          <MessageSquareText aria-hidden className="size-4" />
          Open the conversation
        </Link>
        <TraceLink traceUrl={run.trace_url} />
        {run.sandbox_of && (
          <p className="text-md text-fg-muted">
            A replay of{" "}
            <Link href={`/app/vera/runs/${run.sandbox_of}`} className="text-terracotta underline decoration-terracotta/40 underline-offset-4 hover:decoration-terracotta">
              an earlier run
            </Link>
            : its tools answered from that run&apos;s records, and nothing it proposed could be carried out.
          </p>
        )}
      </div>
    </header>
  );
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-sm text-fg-muted">{term}</dt>
      <dd className="text-md text-fg tabular-nums">{children}</dd>
    </div>
  );
}

function FeedbackText({ feedback }: { feedback: CopilotRunDetail["feedback"] }) {
  if (!feedback) {
    return <span className="text-fg-muted">None given</span>;
  }
  const helpful = feedback.rating === "up";
  return (
    <span className="flex flex-col">
      <span className="inline-flex items-center gap-1.5">
        {helpful ? <ThumbsUp aria-hidden className="size-4 text-jade" /> : <ThumbsDown aria-hidden className="size-4 text-vermilion" />}
        {helpful ? "Helpful" : "Not helpful"}
      </span>
      {feedback.tags.length > 0 && <span className="text-sm text-fg-muted">{feedback.tags.join(", ")}</span>}
      {feedback.comment && <span className="text-sm text-fg-muted">&ldquo;{feedback.comment}&rdquo;</span>}
    </span>
  );
}

/* Graph */

const FRAME_TONES: Record<Tone, string> = {
  neutral: "border-grout",
  brand: "border-terracotta/45",
  success: "border-jade/45",
  warning: "border-marigold/50",
  danger: "border-vermilion/50",
};

const LEGEND = [
  ["done", "Done", "bg-jade"],
  ["running", "Running", "bg-terracotta"],
  ["waiting", "Waiting", "bg-marigold"],
  ["failed", "Failed", "bg-vermilion"],
  ["skipped", "Not taken", "border border-dashed border-fg-muted"],
] as const;

/** The graph, framed in the colour of how the run ended, with a key to its colours. */
function GraphFrame({ run, events }: { run: CopilotRunDetail; events: readonly RunEvent[] }) {
  const { width, height } = graphSize("full");
  const tone: Tone = run.outcome ? OUTCOME_TONES[run.outcome] : run.status === "failed" ? "danger" : "neutral";
  return (
    <figure className="flex flex-col gap-2">
      <div
        className={cn("w-full overflow-hidden rounded-card border-2 bg-surface-1 p-2", FRAME_TONES[tone])}
        style={{ aspectRatio: `${width} / ${height}` }}
        data-testid="run-graph"
        data-outcome={run.outcome ?? undefined}
      >
        <AgentGraph events={events} variant="full" />
      </div>
      <figcaption className="flex flex-wrap items-center justify-between gap-3 text-xs text-fg-muted">
        <ul aria-label="Colours of the steps" className="flex flex-wrap gap-x-4 gap-y-1">
          {LEGEND.map(([state, label, swatch]) => (
            <li key={state} className="flex items-center gap-1.5">
              <span aria-hidden className={cn("size-2.5 rounded-full", swatch)} />
              {label}
            </li>
          ))}
        </ul>
        <span>
          Graph drawn with{" "}
          <a href="https://reactflow.dev" className="underline underline-offset-2 hover:text-fg">
            React Flow
          </a>
        </span>
      </figcaption>
    </figure>
  );
}

const EVENTS_NOTES: Partial<Record<EventsState, string>> = {
  loading: "Reading the run's events…",
  live: "Live: new steps appear as the run goes on",
  reconnecting: "Reconnecting to the run's events…",
  stopped: "The run's events stopped arriving. Reload the page to read them again.",
};

function EventsNote({ state }: { state: EventsState }) {
  return (
    <p role="status" className="text-sm text-fg-muted" data-testid="events-state" data-state={state}>
      {EVENTS_NOTES[state] ?? ""}
    </p>
  );
}

/* Actions */

function ActionList({ actions }: { actions: readonly CopilotActionCard[] }) {
  return (
    <ul className="flex flex-col gap-2">
      {actions.map((action) => {
        const result = actionResultText(action);
        const link = action.result?.link;
        return (
          <li key={action.id} className="flex flex-col gap-2 rounded-tile border border-grout bg-surface-1 p-3" data-testid="run-action" data-status={action.status}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 flex-1 text-md text-fg">{action.summary}</span>
              <RiskChip risk={action.risk} />
              <Badge tone={action.status === "executed" ? "success" : action.status === "failed" ? "danger" : "neutral"}>
                {ACTION_STATUS_LABELS[action.status]}
              </Badge>
            </div>
            {(result || link) && (
              <p className="text-sm text-fg-muted">
                {result}
                {link?.startsWith("/") && (
                  <>
                    {" "}
                    <Link href={link} className="text-terracotta underline decoration-terracotta/40 underline-offset-4 hover:decoration-terracotta">
                      Open it
                    </Link>
                  </>
                )}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function NoSuchRun() {
  return (
    <div className="flex flex-col items-start gap-4" data-testid="run-missing">
      <h2 className="text-2xl text-fg">There is no such run</h2>
      <p className="max-w-prose text-md text-fg-muted">
        This link does not lead to a run you can see. Check that it was copied in full, or pick the run from the list.
      </p>
      <Button asChild variant="secondary">
        <Link href="/app/vera/runs">
          <ArrowLeft aria-hidden />
          All runs
        </Link>
      </Button>
    </div>
  );
}
