import type { ReactNode } from "react";

/** A named group of fields in a form, two to a row on wider screens. */
export function FormSection({ legend, children }: { legend: string; children: ReactNode }) {
  return (
    <fieldset className="grid gap-4 sm:grid-cols-2">
      <legend className="eyebrow mb-3">{legend}</legend>
      {children}
    </fieldset>
  );
}
