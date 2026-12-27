import type { CSSProperties } from "react";
import { ShieldAlert } from "lucide-react";

import { taskText } from "@/lib/copilot/graph";
import { flaggedCountText, flagsInStep, type GuardFlag } from "@/lib/copilot/guard";
import { formatDuration, type BarState, type Timeline as TimelineData, type TimelineBar, type TimelineBreak } from "@/lib/copilot/inspector";
import { cn } from "@/lib/utils";

const BAR_STYLES: Record<BarState, string> = {
  done: "bg-jade/75",
  running: "bg-terracotta animate-pulse motion-reduce:animate-none",
  waiting: "bg-marigold/75",
  cut: "border border-dashed border-vermilion bg-vermilion/25",
};

const BAR_WORDS: Record<BarState, string> = {
  done: "done",
  running: "running",
  waiting: "waiting for approval",
  cut: "cut short",
};

const BREAK_WORDS: Record<TimelineBreak["kind"], string> = {
  approval: "for approval",
  interrupted: "stopped",
};

/** Where on the track a time falls, as a share of the whole. */
function percent(ms: number, totalMs: number): string {
  return `${(ms / totalMs) * 100}%`;
}

function barStyle(bar: TimelineBar, totalMs: number): CSSProperties {
  // A step that took no time on the clock still gets a sliver, so it can be seen.
  return { left: percent(bar.startMs, totalMs), width: `max(3px, ${percent(bar.endMs - bar.startMs, totalMs)})` };
}

function barName(bar: TimelineBar): string {
  const task = taskText(bar.taskId);
  return task ? `${bar.label}, ${task}` : bar.label;
}

/** How many safety-check flags were raised while the bar's step ran (only the steps that run checks get any). */
function flagCount(bar: TimelineBar, flags: readonly GuardFlag[]): number {
  return flagsInStep({ node: bar.node, started_seq: bar.startedSeq, ended_seq: bar.endedSeq }, flags).length;
}

/** "done", or "done, 1 check flagged", for the table. */
function endedWords(bar: TimelineBar, flags: readonly GuardFlag[]): string {
  const count = flagCount(bar, flags);
  return count > 0 ? `${BAR_WORDS[bar.state]}, ${flaggedCountText(count)}` : BAR_WORDS[bar.state];
}

/**
 * The run on a time axis: a bar per step and task, so a plan's tasks that ran
 * side by side overlap. Pauses for a decision are cut out and marked, and so
 * is a step whose safety checks flagged something. The drawing is for the
 * eye; a table under it gives screen readers the same.
 */
export function Timeline({ timeline, flags = [] }: { timeline: TimelineData; flags?: readonly GuardFlag[] }) {
  const { bars, breaks, totalMs, ticks } = timeline;
  if (bars.length === 0) {
    return <p className="text-md text-fg-muted">No step has started yet.</p>;
  }
  return (
    <div data-testid="timeline" data-bars={bars.length}>
      <div aria-hidden className="overflow-x-auto">
        <div className="grid min-w-[36rem] grid-cols-[minmax(9rem,14rem)_1fr] gap-x-3 gap-y-1.5 text-sm">
          <span />
          <div className="relative h-6 border-b border-grout">
            {ticks.map((tick) => (
              <span
                key={tick}
                className="absolute bottom-1 -translate-x-1/2 text-xs whitespace-nowrap text-fg-muted tabular-nums first:translate-x-0"
                style={{ left: percent(tick, totalMs) }}
              >
                {formatDuration(tick)}
              </span>
            ))}
          </div>
          {bars.map((bar) => (
            <TimelineRow key={bar.id} bar={bar} totalMs={totalMs} breaks={breaks} flagged={flagCount(bar, flags) > 0} />
          ))}
        </div>
      </div>
      {!timeline.realTime && (
        <p className="mt-3 text-sm text-fg-muted">
          This run&apos;s events all carry the same time, so each step is laid after the one it followed, by its own duration.
        </p>
      )}
      <TimelineTable timeline={timeline} flags={flags} />
    </div>
  );
}

function TimelineRow({ bar, totalMs, breaks, flagged }: { bar: TimelineBar; totalMs: number; breaks: TimelineBreak[]; flagged: boolean }) {
  return (
    <>
      <span className="flex min-w-0 items-baseline justify-between gap-2" data-bar={bar.id} data-state={bar.state} data-flagged={flagged || undefined}>
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="truncate text-fg">{barName(bar)}</span>
          {flagged && <ShieldAlert aria-hidden className="size-3.5 shrink-0 text-marigold" />}
        </span>
        <span className="shrink-0 text-xs text-fg-muted tabular-nums">{formatDuration(bar.endMs - bar.startMs)}</span>
      </span>
      <div className="relative h-6 rounded-[6px] bg-surface-2">
        {breaks.map((pause) => (
          <span
            key={`${pause.kind}-${pause.atMs}`}
            className="absolute inset-y-0 border-l-2 border-dotted border-marigold"
            style={{ left: percent(pause.atMs, totalMs) }}
          />
        ))}
        <span className={cn("absolute inset-y-1 rounded-[4px]", BAR_STYLES[bar.state])} style={barStyle(bar, totalMs)} />
      </div>
    </>
  );
}

/** The same timeline as a table, for screen readers. */
function TimelineTable({ timeline, flags }: { timeline: TimelineData; flags: readonly GuardFlag[] }) {
  return (
    <table className="sr-only">
      <caption>
        Steps on the timeline, from the start of the run{timeline.breaks.length > 0 ? ", with the pauses cut out" : ""}
      </caption>
      <thead>
        <tr>
          <th scope="col">Step</th>
          <th scope="col">Starts</th>
          <th scope="col">Took</th>
          <th scope="col">How it ended</th>
        </tr>
      </thead>
      <tbody>
        {timeline.bars.map((bar) => (
          <tr key={bar.id}>
            <th scope="row">{barName(bar)}</th>
            <td>{formatDuration(bar.startMs)}</td>
            <td>{formatDuration(bar.endMs - bar.startMs)}</td>
            <td>{endedWords(bar, flags)}</td>
          </tr>
        ))}
        {timeline.breaks.map((pause) => (
          <tr key={`${pause.kind}-${pause.atMs}`}>
            <th scope="row">Paused {BREAK_WORDS[pause.kind]}</th>
            <td>{formatDuration(pause.atMs)}</td>
            <td>{formatDuration(pause.waitedMs)}, cut out</td>
            <td>resumed</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** "Waited 1 min for approval": the pauses, said under the timeline. */
export function PauseNotes({ breaks }: { breaks: TimelineBreak[] }) {
  if (breaks.length === 0) {
    return null;
  }
  return (
    <ul className="flex flex-col gap-1 text-sm text-fg-muted">
      {breaks.map((pause) => (
        <li key={`${pause.kind}-${pause.atMs}`} className="flex items-center gap-2">
          <span aria-hidden className="h-3 border-l-2 border-dotted border-marigold" />
          Waited {formatDuration(pause.waitedMs)} {BREAK_WORDS[pause.kind]} at {formatDuration(pause.atMs)}, not counted above
        </li>
      ))}
    </ul>
  );
}
