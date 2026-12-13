"use client";

import { useId } from "react";

import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { ctcInWords, formatRupeeInput, parseRupees } from "@/lib/recruiting/offers";

interface RupeeFieldProps {
  label: string;
  /** The amount as typed. */
  value: string;
  onChange: (text: string) => void;
  error?: string;
  disabled?: boolean;
  /** Marks the box for the form, which moves focus to it when it has a problem. */
  field?: string;
}

/**
 * An amount of rupees a year. People type it as they like ("1850000" or
 * "18,50,000"); leaving the box regroups it as amounts are written in India,
 * and the tip under it reads it back a year and a month at a time, so a
 * missing zero shows before anything is saved.
 */
export function RupeeField({ label, value, onChange, error, disabled = false, field }: RupeeFieldProps) {
  const id = useId();
  const hint = ctcInWords(value) ?? "Rupees a year, such as 18,50,000.";

  function regroup() {
    const amount = parseRupees(value);
    if (amount !== null) {
      onChange(formatRupeeInput(amount));
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <label htmlFor={id} className="text-sm text-fg-muted">
        {label}
      </label>
      <span className="relative">
        <span aria-hidden className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-md text-fg-muted">
          ₹
        </span>
        <input
          id={id}
          data-field={field}
          inputMode="decimal"
          autoComplete="off"
          spellCheck={false}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          onBlur={regroup}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, hint, error)}
          className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-7 text-md text-fg tabular-nums aria-invalid:border-vermilion disabled:opacity-60"
        />
      </span>
      <FieldMessages id={id} hint={hint} error={error} />
    </div>
  );
}
