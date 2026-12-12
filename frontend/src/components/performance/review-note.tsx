import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";

/** A line of context in the reviews: a due date, a wait, or why there is nothing to do. */
export function ReviewNote({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <p className="flex items-start gap-2.5 rounded-tile border border-grout bg-surface-1 px-4 py-3 text-md text-fg">
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" />
      <span>{children}</span>
    </p>
  );
}
