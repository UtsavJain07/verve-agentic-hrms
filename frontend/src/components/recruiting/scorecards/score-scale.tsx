"use client";

import { useId } from "react";
import { Check } from "lucide-react";

import { FieldMessages } from "@/components/ui/field-message";
import { SCORES, type Score } from "@/lib/recruiting/scorecards";
import { cn } from "@/lib/utils";

interface ScoreScaleProps {
  /** The competency, which names the group for screen readers. */
  label: string;
  /** What is being rated, read with the group. */
  description: string;
  value: Score | undefined;
  onChange: (score: Score) => void;
  error?: string;
  disabled?: boolean;
  /** Marks the group for the form, which moves focus to it when it was left out. */
  field?: string;
}

/**
 * One competency rated 1 to 4, as four segments side by side (two by two on
 * phones). They are native radio buttons, so arrow keys move between them
 * and screen readers announce "3 Meets the bar"; the chosen one carries a
 * tick as well as its colour.
 */
export function ScoreScale({ label, description, value, onChange, error, disabled = false, field }: ScoreScaleProps) {
  const id = useId();
  return (
    <fieldset
      disabled={disabled}
      aria-describedby={error ? `${id}-hint ${id}-error` : `${id}-hint`}
      className="flex min-w-0 flex-col gap-2"
      data-field={field}
      data-testid="score-scale"
    >
      <legend className="text-md font-medium text-fg">{label}</legend>
      <p id={`${id}-hint`} className="-mt-1 text-sm text-fg-muted">
        {description}
      </p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {SCORES.map(({ value: score, label: scoreLabel }) => (
          <label
            key={score}
            className={cn(
              "relative flex cursor-pointer items-center gap-2.5 rounded-tile border border-grout-strong bg-surface-1 px-3 py-2",
              "has-checked:border-terracotta has-checked:bg-terracotta/12 has-checked:shadow-glaze",
              "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
              "has-disabled:cursor-default has-disabled:opacity-60",
            )}
          >
            <input type="radio" name={id} value={score} checked={value === score} onChange={() => onChange(score)} className="sr-only" />
            {/* The space keeps the radio's name "3 Meets the bar"; between flex items it takes no room. */}
            <span className="font-sans text-xl leading-none font-semibold text-fg tabular-nums">{score}</span>{" "}
            <span className="pr-4 text-sm leading-snug text-fg">{scoreLabel}</span>
            {value === score && <Check aria-hidden className="absolute top-1.5 right-1.5 size-3.5 text-terracotta" />}
          </label>
        ))}
      </div>
      <FieldMessages id={id} error={error} />
    </fieldset>
  );
}
