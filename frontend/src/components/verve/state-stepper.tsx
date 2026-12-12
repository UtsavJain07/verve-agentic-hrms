"use client";

import { m } from "motion/react";
import { Check } from "lucide-react";

import { springs } from "@/components/motion/presets";
import { cn } from "@/lib/utils";

export interface StepperStep {
  id: string;
  label: string;
}

/** Work under way on the current step, such as people computed so far. */
export interface StepperProgress {
  done: number;
  total: number;
  /** The progress in words, such as "340 of 1,000 people". */
  text: string;
}

interface StateStepperProps {
  steps: readonly StepperStep[];
  /** The id of the step the thing is at now. */
  current: string;
  /** "full" names every step; "compact" is a row of small tiles for lists and cards. */
  variant?: "full" | "compact";
  /** Shown on the current step while it runs. */
  progress?: StepperProgress | null;
  /** The last step has been reached and is done, not under way (a paid run). */
  complete?: boolean;
  /** Names the list for screen readers, such as "Status of the October 2026 run". */
  label: string;
  className?: string;
}

type StepState = "done" | "current" | "upcoming";

/** Each connector starts a little after the one before it, so the line fills from left to right. */
const CONNECTOR_STAGGER_SECONDS = 0.08;

function stateOf(index: number, currentIndex: number, complete: boolean): StepState {
  if (index < currentIndex || (index === currentIndex && complete)) {
    return "done";
  }
  return index === currentIndex ? "current" : "upcoming";
}

const STATE_WORDS: Record<StepState, string> = {
  done: "done",
  current: "now",
  upcoming: "to come",
};

/**
 * Where something stands in a fixed sequence of states, as a row of tiles
 * joined by a line. Done steps carry a check, the current one is marked for
 * screen readers with aria-current="step" and in words, and the line between
 * two steps fills (scaleX on the tile spring) once the later one is reached.
 * While the current step runs, it shows how far it has got.
 * Needs a MotionProvider above it.
 */
export function StateStepper({ steps, current, variant = "full", progress = null, complete = false, label, className }: StateStepperProps) {
  const found = steps.findIndex((step) => step.id === current);
  const currentIndex = Math.max(0, found);
  const compact = variant === "compact";

  return (
    <ol aria-label={label} data-testid="state-stepper" data-variant={variant} className={cn("flex w-full items-start", className)}>
      {steps.map((step, index) => {
        const state = stateOf(index, currentIndex, complete);
        const last = index === steps.length - 1;
        const reached = index + 1 <= currentIndex;
        const showProgress = state === "current" && progress !== null && progress.total > 0;
        return (
          <li
            key={step.id}
            aria-current={index === currentIndex ? "step" : undefined}
            data-state={state}
            data-step={step.id}
            className={cn("flex min-w-0 flex-col", last ? "flex-none" : "flex-1", compact ? "gap-0" : "gap-2")}
          >
            <div className="flex items-center">
              <Marker state={state} compact={compact} />
              {!last && <Connector filled={reached} order={index} compact={compact} />}
            </div>
            <span
              className={cn(
                compact
                  ? "sr-only"
                  : cn("pr-2 text-sm", state === "current" ? "font-medium text-fg" : "text-fg-muted", state !== "current" && "max-sm:sr-only"),
              )}
            >
              {step.label}
              <span className="sr-only">, {STATE_WORDS[state]}</span>
            </span>
            {showProgress && !compact && <ProgressNote progress={progress} />}
          </li>
        );
      })}
    </ol>
  );
}

function Marker({ state, compact }: { state: StepState; compact: boolean }) {
  return (
    <span
      aria-hidden
      className={cn(
        "grid shrink-0 place-items-center border-2",
        compact ? "size-3.5 rounded-[4px]" : "size-6 rounded-[7px]",
        state === "done" && "border-terracotta bg-terracotta text-on-accent",
        state === "current" && "border-terracotta bg-surface-1",
        state === "upcoming" && "border-grout-strong bg-transparent",
      )}
    >
      {state === "done" && !compact && <Check className="size-3.5" strokeWidth={3} />}
      {state === "current" && <span className={cn("rounded-[2px] bg-terracotta", compact ? "size-1" : "size-2")} />}
    </span>
  );
}

/** The line to the next step: a track, and a fill that springs across once that step is reached. */
function Connector({ filled, order, compact }: { filled: boolean; order: number; compact: boolean }) {
  return (
    <span aria-hidden className={cn("relative mx-1 block flex-1 overflow-hidden rounded-chip bg-grout-strong", compact ? "h-0.5" : "h-1")}>
      <m.span
        data-filled={filled}
        className="absolute inset-0 origin-left rounded-chip bg-terracotta"
        initial={{ scaleX: 0 }}
        animate={{ scaleX: filled ? 1 : 0 }}
        transition={{ ...springs.tile, delay: order * CONNECTOR_STAGGER_SECONDS }}
      />
    </span>
  );
}

/** "340 of 1,000 people" under the running step, with a bar that grows as it goes. */
function ProgressNote({ progress }: { progress: StepperProgress }) {
  const fraction = Math.min(1, Math.max(0, progress.done / progress.total));
  return (
    <span className="flex flex-col gap-1 pr-3" data-testid="stepper-progress">
      <span className="text-xs text-fg-muted tabular-nums">{progress.text}</span>
      <span aria-hidden className="relative block h-1 w-full max-w-28 overflow-hidden rounded-chip bg-grout-strong">
        <m.span
          className="absolute inset-0 origin-left rounded-chip bg-terracotta"
          initial={{ scaleX: 0 }}
          animate={{ scaleX: fraction }}
          transition={springs.tile}
        />
      </span>
    </span>
  );
}
