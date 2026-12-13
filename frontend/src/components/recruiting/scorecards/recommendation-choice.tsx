"use client";

import { useId } from "react";
import { Check } from "lucide-react";

import { FieldMessages } from "@/components/ui/field-message";
import { RECOMMENDATIONS, type Recommendation } from "@/lib/recruiting/scorecards";
import { cn } from "@/lib/utils";

interface RecommendationChoiceProps {
  value: Recommendation | null;
  onChange: (recommendation: Recommendation) => void;
  error?: string;
  disabled?: boolean;
  /** Marks the group for the form, which moves focus to it when it was left out. */
  field?: string;
}

/**
 * The panelist's recommendation, from "Strong no" to "Strong yes". Native
 * radio buttons named by the short answer; what each one means is read as
 * its description.
 */
export function RecommendationChoice({ value, onChange, error, disabled = false, field }: RecommendationChoiceProps) {
  const id = useId();
  return (
    <fieldset
      disabled={disabled}
      aria-describedby={error ? `${id}-error` : undefined}
      className="flex min-w-0 flex-col gap-2"
      data-field={field}
    >
      <legend className="mb-1 text-md font-medium text-fg">Your recommendation</legend>
      <div className="grid gap-2 sm:grid-cols-4">
        {RECOMMENDATIONS.map(({ value: recommendation, label, description }) => (
          <label
            key={recommendation}
            className={cn(
              "relative flex cursor-pointer flex-col gap-0.5 rounded-tile border border-grout-strong bg-surface-1 px-3 py-2.5",
              "has-checked:border-terracotta has-checked:bg-terracotta/12 has-checked:shadow-glaze",
              "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
              "has-disabled:cursor-default has-disabled:opacity-60",
            )}
          >
            <input
              type="radio"
              name={id}
              value={recommendation}
              checked={value === recommendation}
              onChange={() => onChange(recommendation)}
              aria-label={label}
              aria-describedby={`${id}-${recommendation}`}
              className="sr-only"
            />
            <span className="pr-4 text-md font-medium text-fg">{label}</span>
            <span id={`${id}-${recommendation}`} className="text-sm text-fg-muted">
              {description}
            </span>
            {value === recommendation && <Check aria-hidden className="absolute top-2 right-2 size-3.5 text-terracotta" />}
          </label>
        ))}
      </div>
      <FieldMessages id={id} error={error} />
    </fieldset>
  );
}
