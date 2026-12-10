import { useId, type ComponentProps, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

import { cn } from "@/lib/utils";

import { FieldMessages, describedBy } from "./field-message";

interface SelectFieldProps extends ComponentProps<"select"> {
  label: string;
  /** Hide the label visually (it still names the control for screen readers). */
  hideLabel?: boolean;
  /** A tip under the control. */
  hint?: ReactNode;
  /** What is wrong with the choice, once it has been checked. */
  error?: string;
  children: ReactNode;
}

/**
 * A native <select> in Verve's style. Native, because the browser then
 * handles the keyboard, touch pickers and screen readers on every platform.
 */
export function SelectField({ label, hideLabel = false, hint, error, className, id, children, ...props }: SelectFieldProps) {
  const generatedId = useId();
  const selectId = id ?? generatedId;
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={selectId} className={cn("text-sm text-fg-muted", hideLabel && "sr-only")}>
        {label}
      </label>
      <span className="relative">
        <select
          id={selectId}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(selectId, hint, error)}
          className="h-10 w-full cursor-pointer appearance-none rounded-tile border border-grout-strong bg-surface-1 pr-9 pl-3 text-md text-fg aria-invalid:border-vermilion"
          {...props}
        >
          {children}
        </select>
        <ChevronDown aria-hidden className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-fg-muted" />
      </span>
      <FieldMessages id={selectId} hint={hint} error={error} />
    </div>
  );
}
