import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export interface Fact {
  term: string;
  detail: ReactNode;
}

/** Label and value pairs in a tidy grid, as a description list for screen readers. */
export function FactList({ facts, className }: { facts: Fact[]; className?: string }) {
  return (
    <dl className={cn("grid gap-x-6 gap-y-4 sm:grid-cols-2", className)}>
      {facts.map(({ term, detail }) => (
        <div key={term} className="flex min-w-0 flex-col gap-1">
          <dt className="text-sm text-fg-muted">{term}</dt>
          <dd className="min-w-0 text-md break-words text-fg">{detail}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A value that was never filled in, in muted words rather than a blank. */
export function NotGiven({ children = "Not given" }: { children?: ReactNode }) {
  return <span className="text-fg-muted">{children}</span>;
}

/** A titled card that holds one part of a profile section. */
export function ProfileCard({ title, action, children, className }: { title: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn("glaze flex flex-col gap-5 rounded-card border border-grout p-6", className)}>
      <div className="flex items-start justify-between gap-3">
        <h3 className="text-lg text-fg">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}
