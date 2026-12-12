"use client";

import { useId, type Ref } from "react";
import { Check } from "lucide-react";

import { FieldMessages } from "@/components/ui/field-message";
import { RATINGS } from "@/lib/performance/labels";
import type { Rating } from "@/lib/performance/types";
import { cn } from "@/lib/utils";

interface RatingTilesProps {
  /** The question the rating answers; it names the group for screen readers. */
  legend: string;
  value: Rating | null;
  onChange: (rating: Rating) => void;
  error?: string;
  disabled?: boolean;
  /** The group, so a form can move focus to it when no rating was chosen. */
  groupRef?: Ref<HTMLFieldSetElement>;
}

/**
 * The five ratings as tiles side by side (stacked on phones). They are native
 * radio buttons, so arrow keys move between them and screen readers announce
 * "3 of 5"; the chosen tile is marked with a tick as well as its colour.
 */
export function RatingTiles({ legend, value, onChange, error, disabled = false, groupRef }: RatingTilesProps) {
  const id = useId();
  return (
    <fieldset ref={groupRef} disabled={disabled} aria-describedby={error ? `${id}-error` : undefined} className="flex min-w-0 flex-col gap-2" data-testid="rating-tiles">
      <legend className="mb-2 text-sm text-fg-muted">{legend}</legend>
      <div className="grid gap-2 sm:grid-cols-5">
        {RATINGS.map(({ value: rating, label }) => {
          const checked = value === rating;
          return (
            <label
              key={rating}
              className={cn(
                "relative flex cursor-pointer items-center gap-3 rounded-tile border border-grout-strong bg-surface-1 px-3 py-2.5 sm:flex-col sm:items-start sm:gap-1.5 sm:py-3",
                "transition-transform duration-ui ease-snappy hover:-translate-y-px motion-reduce:transition-none motion-reduce:hover:translate-y-0",
                "has-checked:border-terracotta has-checked:bg-terracotta/12 has-checked:shadow-glaze",
                "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
                "has-disabled:cursor-default has-disabled:opacity-60 has-disabled:hover:translate-y-0",
              )}
            >
              <input type="radio" name={id} value={rating} checked={checked} onChange={() => onChange(rating)} className="sr-only" />
              {/* The space keeps the radio's name "3 Meets expectations"; between flex items it takes no room. */}
              <span className="font-sans text-2xl leading-none font-semibold text-fg tabular-nums">{rating}</span>{" "}
              <span className="text-sm leading-snug text-fg">{label}</span>
              {checked && <Check aria-hidden className="absolute top-2 right-2 size-4 text-terracotta" />}
            </label>
          );
        })}
      </div>
      <FieldMessages id={id} error={error} />
    </fieldset>
  );
}
