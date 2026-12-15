"use client";

import { Check, LoaderCircle, X } from "lucide-react";
import { Tooltip } from "radix-ui";

import { toolLabel } from "@/lib/copilot/format";
import type { ToolCall } from "@/lib/copilot/reducer";
import { cn } from "@/lib/utils";

const STATE_TEXT: Record<ToolCall["state"], string> = {
  running: "working",
  ok: "done",
  failed: "failed",
};

/** What the tooltip says: the line the tool gave back, why it failed, or that it is still working. */
function detailOf(call: ToolCall): string {
  if (call.state === "running") {
    return "Still working…";
  }
  if (call.state === "failed") {
    return call.summary || call.error || "This lookup gave nothing back.";
  }
  return call.summary || "Done.";
}

/**
 * One tool call of Vera's, as a chip: what it does, with a spinner while it
 * runs that settles to a tick or a cross. What it gave back shows in a
 * tooltip on hover or focus (pay details only for their owner, as the API
 * sends them).
 */
export function ToolChip({ call }: { call: ToolCall }) {
  const label = toolLabel(call.tool);
  return (
    <Tooltip.Root delayDuration={200}>
      <Tooltip.Trigger asChild>
        <button
          type="button"
          data-testid="tool-chip"
          data-tool={call.tool}
          data-call-state={call.state}
          className={cn(
            "inline-flex h-7 max-w-full items-center gap-1.5 rounded-chip border px-2.5 text-xs font-medium text-fg",
            call.state === "failed" ? "border-vermilion/45 bg-vermilion/10" : "border-lapis/35 bg-lapis/8",
          )}
        >
          {call.state === "running" && <LoaderCircle aria-hidden className="size-3.5 shrink-0 animate-spin text-lapis motion-reduce:animate-none" />}
          {call.state === "ok" && <Check aria-hidden className="size-3.5 shrink-0 text-jade" />}
          {call.state === "failed" && <X aria-hidden className="size-3.5 shrink-0 text-vermilion" />}
          <span className="truncate">{label}</span>
          <span className="sr-only">, {STATE_TEXT[call.state]}</span>
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          side="top"
          sideOffset={6}
          collisionPadding={12}
          className="enter-dialog z-50 max-w-[min(22rem,calc(100vw-2rem))] rounded-tile border border-grout-strong bg-surface-2 px-3 py-2 text-sm text-fg shadow-glaze"
        >
          {detailOf(call)}
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

/** The run's tool calls in the order they were made, under one tooltip provider. */
export function ToolChips({ calls }: { calls: readonly ToolCall[] }) {
  if (calls.length === 0) {
    return null;
  }
  return (
    <Tooltip.Provider>
      <ul aria-label="What Vera looked up" className="flex flex-wrap gap-1.5">
        {calls.map((call) => (
          <li key={call.callId} className="max-w-full">
            <ToolChip call={call} />
          </li>
        ))}
      </ul>
    </Tooltip.Provider>
  );
}
