"use client";

import { useEffect, useState } from "react";
import { Pause, Play, RotateCcw, StepForward, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import type { RunEvent } from "@/lib/copilot/graph";
import { SPEEDS, inOrder, replaySchedule, type ReplaySpeed } from "@/lib/copilot/inspector";

/*
 * Replay re-applies the run's stored events to the graph one by one, at the
 * pace they happened (pauses for a decision cut short), so the run can be
 * watched again. Nothing is sent to the API: it is the same events, shown
 * again.
 */

export interface Replay {
  /** The events the graph shows: all of them, or the first `position` while replaying. */
  shown: RunEvent[];
  /** How many events are applied, or null when the whole run is shown. */
  position: number | null;
  total: number;
  playing: boolean;
  speed: ReplaySpeed;
  play: () => void;
  pause: () => void;
  step: () => void;
  seek: (position: number) => void;
  stop: () => void;
  setSpeed: (speed: ReplaySpeed) => void;
}

export function useReplay(events: readonly RunEvent[]): Replay {
  const ordered = inOrder(events);
  const schedule = replaySchedule(ordered);
  const total = ordered.length;
  const [position, setPosition] = useState<number | null>(null);
  const [wantsToPlay, setWantsToPlay] = useState(false);
  const [speed, setSpeed] = useState<ReplaySpeed>(1);
  // It stops by itself at the last event; asking to play again starts over.
  const playing = wantsToPlay && position !== null && position < total;

  useEffect(() => {
    if (!playing) {
      return;
    }
    const timer = setTimeout(() => setPosition(position + 1), schedule[position]! / speed);
    return () => clearTimeout(timer);
  }, [playing, position, schedule, speed]);

  return {
    shown: position === null ? ordered : ordered.slice(0, position),
    position,
    total,
    playing,
    speed,
    play: () => {
      if (position === null || position >= total) {
        setPosition(0);
      }
      setWantsToPlay(true);
    },
    pause: () => setWantsToPlay(false),
    step: () => {
      setWantsToPlay(false);
      setPosition(Math.min(total, (position ?? 0) + 1));
    },
    seek: (next) => {
      setWantsToPlay(false);
      setPosition(next);
    },
    stop: () => {
      setWantsToPlay(false);
      setPosition(null);
    },
    setSpeed,
  };
}

const SPEED_CHOICES = SPEEDS.map((speed) => ({ value: String(speed), label: `${speed}×` }));

function progressText(replay: Replay): string {
  return replay.position === null ? `All ${replay.total} events` : `${replay.position} of ${replay.total} events`;
}

/** Play, pause, one event at a time, how fast, and where in the run. */
export function ReplayControls({ replay }: { replay: Replay }) {
  const { position, total, playing } = replay;
  const atEnd = position !== null && position >= total;
  return (
    <div
      className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-1 p-3"
      data-testid="replay-controls"
      data-position={position ?? "all"}
      data-playing={playing}
    >
      <div className="flex flex-wrap items-end gap-2">
        {playing ? (
          <Button variant="secondary" onClick={replay.pause}>
            <Pause aria-hidden />
            Pause
          </Button>
        ) : (
          <Button variant="secondary" onClick={replay.play} disabled={total === 0}>
            {atEnd ? <RotateCcw aria-hidden /> : <Play aria-hidden />}
            {position === null ? "Replay" : atEnd ? "Replay again" : "Play"}
          </Button>
        )}
        <Button variant="ghost" onClick={replay.step} disabled={total === 0 || atEnd}>
          <StepForward aria-hidden />
          Step
        </Button>
        {position !== null && (
          <Button variant="ghost" onClick={replay.stop}>
            <X aria-hidden />
            Show the whole run
          </Button>
        )}
        <SegmentedChoice
          legend="Speed"
          hideLegend
          choices={SPEED_CHOICES}
          value={String(replay.speed)}
          onChange={(value) => replay.setSpeed(Number(value) as ReplaySpeed)}
          className="ml-auto w-48"
        />
      </div>
      <div className="flex items-center gap-3 text-sm text-fg-muted">
        <input
          type="range"
          aria-label="Replay position"
          min={0}
          max={total}
          value={position ?? total}
          aria-valuetext={progressText(replay)}
          onChange={(event) => replay.seek(Number(event.target.value))}
          disabled={total === 0}
          className="h-2 min-w-0 flex-1 cursor-pointer accent-terracotta"
        />
        <span aria-hidden className="w-32 shrink-0 text-right tabular-nums">
          {progressText(replay)}
        </span>
      </div>
    </div>
  );
}
