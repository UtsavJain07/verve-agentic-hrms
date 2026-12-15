"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { graphView, stepText, type GraphVariant, type RunEvent } from "@/lib/copilot/graph";
import { cn } from "@/lib/utils";

/* React Flow is heavy: the drawing arrives in a chunk of its own, behind an outline of the same size. */
const GraphCanvas = dynamic(() => import("./graph-canvas"), {
  ssr: false,
  loading: () => <Skeleton className="size-full rounded-card" />,
});

export interface AgentGraphProps {
  /** The run's events, in order; the graph is worked out from them alone, so it can be replayed. */
  events: readonly RunEvent[];
  /** "mini" beside a conversation (round marks); "full" in the Run Inspector (named cards). */
  variant: GraphVariant;
}

/**
 * Vera's graph for one run: every step lit by what the run did there
 * (running, done, waiting, failed, skipped), a plan's tasks as a stack of
 * their own steps, and the way the run went drawn over the ways it did not
 * take. It fills its box. The drawing is for the eye; a visually hidden list
 * says the same for screen readers.
 */
export default function AgentGraph({ events, variant }: AgentGraphProps) {
  const view = graphView(events);
  return (
    <div className="relative size-full" data-testid="agent-graph" data-variant={variant} data-phase={view.phase}>
      <div aria-hidden className={cn("size-full", variant === "full" && "min-h-40")}>
        <GraphCanvas view={view} variant={variant} />
      </div>
      <ol aria-label="Steps of this run" className="sr-only">
        {view.steps.map((step) => (
          <li key={step.id} data-step={step.id} data-state={step.state}>
            {stepText(step, view.phase)}
          </li>
        ))}
      </ol>
    </div>
  );
}
