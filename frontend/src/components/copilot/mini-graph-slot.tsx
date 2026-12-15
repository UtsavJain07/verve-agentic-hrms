"use client";

import dynamic from "next/dynamic";

import { afterPageIdle } from "@/lib/browser/after-load";
import type { RunEvent } from "@/lib/copilot/events";

/** The space the small graph takes, kept from the start so nothing below it moves when it arrives. */
export const MINI_GRAPH_HEIGHT = "h-40";

function GraphPlaceholder() {
  return <div aria-hidden data-testid="mini-graph-placeholder" className="size-full rounded-tile border border-dashed border-grout bg-surface-1/60" />;
}

/*
 * The graph draws with a large library of its own, so it is never part of
 * the first download: it loads once the page is idle, while its placeholder
 * holds its place.
 */
const AgentGraph = dynamic(() => afterPageIdle().then(() => import("./graph/agent-graph")), {
  ssr: false,
  loading: GraphPlaceholder,
});

/**
 * The run's steps as a small graph beside the answer: which specialists the
 * plan reached, which step is running and which are done. Its space is
 * reserved first; the graph replays the run's events once it has loaded.
 */
export function MiniGraphSlot({ events }: { events: readonly RunEvent[] }) {
  return (
    <div data-testid="mini-graph-slot" className={`${MINI_GRAPH_HEIGHT} w-full`}>
      <AgentGraph events={events} variant="mini" />
    </div>
  );
}
