"use client";

import type { ComponentType, SVGProps } from "react";
import { CircleCheck, CircleX, DatabaseZap, Hourglass, LoaderCircle, ScanText, Scissors, TriangleExclamationPoint, Waypoints } from "lucide-react";

import { Tile, type TileAccent } from "@/components/verve/tile";
import { useReducedMotion } from "@/components/motion/reduced-motion";
import { fullyEmbedded, stageAnnouncement, stageViews, type Stage, type StageState, type StageView } from "@/lib/knowledge/pipeline";
import type { QueuedStep } from "@/lib/knowledge/stage-queue";
import { cn } from "@/lib/utils";

import styles from "./pipeline.module.css";

type Icon = ComponentType<SVGProps<SVGSVGElement>>;

const STAGE_ICONS: Record<Stage, Icon> = { parse: ScanText, chunk: Scissors, embed: Waypoints, index: DatabaseZap };

const STATE_ICONS: Record<StageState, Icon> = {
  waiting: Hourglass,
  running: LoaderCircle,
  done: CircleCheck,
  partial: TriangleExclamationPoint,
  failed: CircleX,
};

const STATE_WORDS: Record<StageState, string> = {
  waiting: "Waiting",
  running: "Running",
  done: "Done",
  partial: "Keyword search only",
  failed: "Failed",
};

const STATE_ACCENTS: Partial<Record<StageState, TileAccent>> = { running: "lapis", done: "jade", partial: "marigold", failed: "vermilion" };

// Full class strings, so Tailwind can find them when it scans the source.
const STATE_TEXT: Record<StageState, string> = {
  waiting: "text-fg-muted",
  running: "text-lapis",
  done: "text-jade",
  partial: "text-marigold",
  failed: "text-vermilion",
};

/** How many small tiles flow between two stages at once. */
const FLOW_TILES = 3;

interface PipelineVizProps {
  /** The moment of the reading on screen, from `useStageQueue`. */
  step: QueuedStep;
  /** Names the list for screen readers, such as "Reading Desk booking policy". */
  label: string;
  className?: string;
}

/**
 * A policy's file being read, as four tiles from Parse to Index. Each tile
 * shows its stage's counts as they grow and, once done, how long it took;
 * while a stage runs, small tiles flow from it to the next. A screen reader
 * hears each stage once as it starts, never the counts ticking within it.
 * With reduced motion nothing flows and changed counts only fade in.
 */
export function PipelineViz({ step, label, className }: PipelineVizProps) {
  const reducedMotion = useReducedMotion();
  const views = stageViews(step.snapshot, step.failedAt);
  const keywordOnly = step.snapshot.status === "indexed" && !fullyEmbedded(step.snapshot);

  return (
    <div className={cn("flex flex-col gap-3", className)} data-testid="pipeline" data-status={step.snapshot.status}>
      <ol aria-label={label} className="flex flex-col">
        {views.map((view, index) => (
          <li key={view.stage} className="flex flex-col" data-stage={view.stage} data-state={view.state}>
            <StageTile view={view} />
            {index < views.length - 1 && <Flow running={view.state === "running" && !reducedMotion} />}
          </li>
        ))}
      </ol>
      {keywordOnly && (
        <p className="flex items-start gap-2 text-sm text-marigold" data-testid="keyword-only">
          <TriangleExclamationPoint aria-hidden className="mt-0.5 size-4 shrink-0" />
          Keyword search only until the embeddings finish. Search by meaning follows once they do.
        </p>
      )}
      <p aria-live="polite" className="sr-only" data-testid="pipeline-announcement">
        {stageAnnouncement(step.snapshot)}
      </p>
    </div>
  );
}

function StageTile({ view }: { view: StageView }) {
  const StageIcon = STAGE_ICONS[view.stage];
  const StateIcon = STATE_ICONS[view.state];
  const waiting = view.state === "waiting";
  return (
    <Tile
      variant={waiting ? "outline" : "glazed"}
      accent={STATE_ACCENTS[view.state]}
      tilt={false}
      className={cn(view.state === "running" && styles.running)}
    >
      <div className="flex items-start gap-3">
        <span
          aria-hidden
          className={cn("grid size-9 shrink-0 place-items-center rounded-[10px] border", waiting ? "border-grout-strong text-fg-muted" : "border-grout bg-surface-3 text-fg")}
        >
          <StageIcon className="size-4.5" />
        </span>
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex items-baseline justify-between gap-3">
            <span className={cn("font-medium", waiting ? "text-fg-muted" : "text-fg")}>{view.label}</span>
            <span className={cn("flex shrink-0 items-center gap-1.5 text-xs tabular-nums", STATE_TEXT[view.state])}>
              <StateIcon aria-hidden className={cn("size-3.5", view.state === "running" && "animate-spin motion-reduce:animate-none")} />
              {STATE_WORDS[view.state]}
              {view.time && <span className="text-fg-muted">· {view.time}</span>}
            </span>
          </div>
          {view.detail && (
            <span key={view.detail} className={cn(styles.count, "text-sm tabular-nums", view.state === "failed" ? "text-vermilion" : "text-fg-muted")}>
              {view.detail}
            </span>
          )}
        </div>
      </div>
    </Tile>
  );
}

/** The gap between two stages; while the upper one runs, small tiles flow down through it. */
function Flow({ running }: { running: boolean }) {
  return (
    <span aria-hidden className="relative mx-auto block h-6 w-3 overflow-hidden" data-flowing={running}>
      <span className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-grout-strong" />
      {running &&
        Array.from({ length: FLOW_TILES }, (_, index) => <span key={index} className={styles.flowTile} style={{ "--flow-index": index }} />)}
    </span>
  );
}
