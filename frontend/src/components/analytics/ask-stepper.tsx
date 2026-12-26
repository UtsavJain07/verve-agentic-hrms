import { Check } from "lucide-react";

import { ASK_STEPS } from "@/lib/analytics/answers";
import { cn } from "@/lib/utils";

type StepState = "done" | "current" | "upcoming";

const STATE_WORDS: Record<StepState, string> = { done: "done", current: "in progress", upcoming: "to come" };

/**
 * Where a question stands: writing the SQL, checking it, running it, drawing
 * the chart. Steps before `step` are done and the current one pulses (it
 * holds still when motion is reduced). The words say the same as the marks.
 */
export function AskStepper({ step }: { step: number }) {
  return (
    <div data-testid="ask-stepper" data-step={step} className="rounded-card border border-grout bg-surface-1 px-4 py-3.5">
      <ol aria-label="Progress of your question" className="flex flex-wrap items-center gap-x-2 gap-y-2.5">
        {ASK_STEPS.map(({ label }, index) => {
          const state: StepState = index < step ? "done" : index === step ? "current" : "upcoming";
          return (
            <li key={label} data-state={state} aria-current={state === "current" ? "step" : undefined} className="flex items-center gap-2 text-sm">
              {index > 0 && <span aria-hidden className={cn("h-px w-6", state === "upcoming" ? "bg-grout-strong" : "bg-lapis/60")} />}
              <span
                aria-hidden
                className={cn(
                  "grid size-5 shrink-0 place-items-center rounded-full border",
                  state === "done" && "border-lapis bg-lapis/15 text-fg",
                  state === "current" && "border-lapis",
                  state === "upcoming" && "border-grout-strong",
                )}
              >
                {state === "done" && <Check className="size-3" />}
                {state === "current" && <span className="size-2 animate-pulse rounded-full bg-lapis motion-reduce:animate-none" />}
              </span>
              <span className={state === "upcoming" ? "text-fg-muted" : "text-fg"}>
                {label}
                <span className="sr-only">: {STATE_WORDS[state]}</span>
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
