import { useId, type ComponentProps, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { FieldMessages, describedBy } from "./field-message";

interface TextFieldProps extends ComponentProps<"input"> {
  label: string;
  /** A tip under the box, such as the expected format. */
  hint?: ReactNode;
  /** What is wrong with the value, once it has been checked. */
  error?: string;
  /** Marks the field as one that may stay empty. */
  optional?: boolean;
}

/** A labelled text box with its tip and error message, ready for react-hook-form's register(). */
export function TextField({ label, hint, error, optional = false, className, id, ...props }: TextFieldProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={inputId} className="text-sm text-fg-muted">
        {label}
        {optional && " (optional)"}
      </label>
      <input
        id={inputId}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(inputId, hint, error)}
        className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 px-3 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
        {...props}
      />
      <FieldMessages id={inputId} hint={hint} error={error} />
    </div>
  );
}
