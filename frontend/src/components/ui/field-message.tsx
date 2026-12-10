import type { ReactNode } from "react";
import { CircleAlert } from "lucide-react";

/*
 * The small print under a form control: a tip about the expected value, and
 * what is wrong with it once it has been checked. Controls point at both with
 * aria-describedby, so screen readers read them with the label.
 */

/** The ids a control's aria-describedby should list, or undefined when there is nothing to describe. */
export function describedBy(id: string, hint: ReactNode, error: string | undefined): string | undefined {
  const ids = [hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean);
  return ids.length > 0 ? ids.join(" ") : undefined;
}

export function FieldMessages({ id, hint, error }: { id: string; hint?: ReactNode; error?: string }) {
  return (
    <>
      {hint && (
        <p id={`${id}-hint`} className="text-xs text-fg-muted">
          {hint}
        </p>
      )}
      {error && (
        // Error words stay in the main ink for contrast; the red icon marks them as an error.
        <p id={`${id}-error`} className="flex items-start gap-1.5 text-sm text-fg">
          <CircleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-vermilion" />
          {error}
        </p>
      )}
    </>
  );
}
