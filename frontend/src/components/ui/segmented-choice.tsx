"use client";

import { useId } from "react";
import type { LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";

export interface Choice<T extends string> {
  value: T;
  label: string;
  icon?: LucideIcon;
}

interface SegmentedChoiceProps<T extends string> {
  /** What is being chosen; it names the group for screen readers. */
  legend: string;
  hideLegend?: boolean;
  choices: readonly Choice<T>[];
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
  className?: string;
}

/**
 * A few mutually exclusive options side by side. They are native radio
 * buttons, so arrow keys, focus and announcements work as the browser does
 * them; the visible labels are what people click.
 */
export function SegmentedChoice<T extends string>({ legend, hideLegend = false, choices, value, onChange, disabled = false, className }: SegmentedChoiceProps<T>) {
  const name = useId();
  return (
    <fieldset disabled={disabled} className={cn("min-w-0", className)}>
      <legend className={cn("mb-1.5 text-sm text-fg-muted", hideLegend && "sr-only")}>{legend}</legend>
      <div className="flex w-full gap-1 rounded-tile border border-grout-strong bg-surface-1 p-1">
        {choices.map(({ value: choice, label, icon: Icon }) => (
          <label
            key={choice}
            className={cn(
              "flex h-9 min-w-0 flex-1 cursor-pointer items-center justify-center gap-2 rounded-[7px] px-3 text-md text-fg-muted",
              "hover:text-fg has-checked:bg-surface-3 has-checked:text-fg has-checked:shadow-glaze",
              "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
              "has-disabled:cursor-default has-disabled:opacity-60",
            )}
          >
            <input type="radio" name={name} value={choice} checked={value === choice} onChange={() => onChange(choice)} className="sr-only" />
            {Icon && <Icon aria-hidden className="size-4 shrink-0" strokeWidth={1.75} />}
            <span className="truncate">{label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
