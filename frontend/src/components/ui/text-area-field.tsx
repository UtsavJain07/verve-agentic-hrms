import { useId, type ComponentProps, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { FieldMessages, describedBy } from "./field-message";

interface TextAreaFieldProps extends ComponentProps<"textarea"> {
  label: string;
  /** A tip under the box. */
  hint?: ReactNode;
  /** What is wrong with the text, once it has been checked. */
  error?: string;
}

/** A labelled multi-line text box with its tip and error message. */
export function TextAreaField({ label, hint, error, className, id, rows = 3, ...props }: TextAreaFieldProps) {
  const generatedId = useId();
  const fieldId = id ?? generatedId;
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={fieldId} className="text-sm text-fg-muted">
        {label}
      </label>
      <textarea
        id={fieldId}
        rows={rows}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(fieldId, hint, error)}
        className="w-full resize-y rounded-tile border border-grout-strong bg-surface-1 px-3 py-2 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
        {...props}
      />
      <FieldMessages id={fieldId} hint={hint} error={error} />
    </div>
  );
}
