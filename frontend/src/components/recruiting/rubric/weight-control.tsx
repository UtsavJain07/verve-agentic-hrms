"use client";

import { useId, useState, type KeyboardEvent } from "react";
import { Slider } from "radix-ui";

import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { WEIGHT_STEP, WEIGHT_TOTAL } from "@/lib/recruiting/rubric";

interface WeightControlProps {
  /** The criterion's name, or "criterion 2" before it has one: it names both controls. */
  label: string;
  value: number;
  /** A new weight, from the slider at once or from the box when it is left; the editor re-balances the others. */
  onChange: (weight: number) => void;
  disabled?: boolean;
  error?: string;
}

/**
 * A criterion's weight: a slider that moves in steps of 5 (arrow keys, or
 * dragging), and a box for an exact number. The box takes effect when it is
 * left or Enter is pressed, so typing "35" never passes through "3".
 */
export function WeightControl({ label, value, onChange, disabled = false, error }: WeightControlProps) {
  const inputId = useId();
  // What is being typed, until it takes effect; null shows the weight itself.
  const [typed, setTyped] = useState<string | null>(null);

  function commit() {
    if (typed === null) {
      return;
    }
    const weight = Number(typed);
    setTyped(null);
    if (typed.trim() !== "" && Number.isFinite(weight)) {
      onChange(weight);
    }
  }

  function commitOnEnter(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      // Enter in the box sets the weight; it never submits the form.
      event.preventDefault();
      commit();
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="flex items-center gap-4">
        <Slider.Root
          className="relative flex h-6 min-w-0 flex-1 touch-none items-center select-none data-disabled:opacity-50"
          min={0}
          max={WEIGHT_TOTAL}
          step={WEIGHT_STEP}
          value={[value]}
          onValueChange={([next]) => {
            if (next !== undefined && next !== value) {
              onChange(next);
            }
          }}
          disabled={disabled}
        >
          <Slider.Track className="relative h-1.5 grow overflow-hidden rounded-full bg-surface-3">
            <Slider.Range className="absolute h-full rounded-full bg-terracotta" />
          </Slider.Track>
          <Slider.Thumb
            aria-label={`Weight of ${label}`}
            className="block size-5 rounded-full border-2 border-terracotta bg-surface-1 shadow-glaze transition-transform duration-hover hover:scale-110 motion-reduce:transition-none"
          />
        </Slider.Root>
        <div className="flex items-center gap-1.5">
          <label htmlFor={inputId} className="text-sm text-fg-muted">
            Weight<span className="sr-only"> of {label}, in percent</span>
          </label>
          <input
            id={inputId}
            type="number"
            inputMode="numeric"
            min={1}
            max={WEIGHT_TOTAL}
            step={1}
            value={typed ?? String(value)}
            onChange={(event) => setTyped(event.target.value)}
            onBlur={commit}
            onKeyDown={commitOnEnter}
            disabled={disabled}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy(inputId, undefined, error)}
            className="h-9 w-16 rounded-tile border border-grout-strong bg-surface-1 px-2 text-right text-md text-fg tabular-nums aria-invalid:border-vermilion"
            data-testid="weight-input"
          />
          <span aria-hidden className="text-sm text-fg-muted">
            %
          </span>
        </div>
      </div>
      <FieldMessages id={inputId} error={error} />
    </div>
  );
}
