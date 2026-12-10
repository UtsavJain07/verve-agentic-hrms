import type { ReactNode } from "react";

import { MosaicIllustration } from "@/components/verve/mosaic-illustration";
import type { Problem } from "@/lib/problem";
import { cn } from "@/lib/utils";

interface ProblemViewProps {
  problem: Problem;
  /** Buttons or links that help the user recover. */
  actions?: ReactNode;
  /** The heading level that fits the page outline. */
  headingLevel?: "h1" | "h2";
  className?: string;
}

/**
 * Renders a problem+json error in plain words: what failed, what to try, and
 * a reference the server logs can be searched for. Never shows stack traces
 * or raw exception text.
 */
export function ProblemView({ problem, actions, headingLevel = "h1", className }: ProblemViewProps) {
  const Heading = headingLevel;
  return (
    <section className={cn("flex flex-col items-start gap-6", className)}>
      <MosaicIllustration variant="broken" />
      <div className="flex flex-col gap-3">
        <p className="font-mono text-xs tracking-widest text-fg-muted uppercase">Error {problem.status}</p>
        <Heading className="text-2xl text-fg sm:text-3xl">{problem.title}</Heading>
        {problem.detail && <p className="max-w-prose text-base text-fg-muted">{problem.detail}</p>}
        {problem.errors && problem.errors.length > 0 && (
          <ul className="flex flex-col gap-1 text-md text-fg-muted">
            {problem.errors.map((fieldError) => (
              <li key={`${fieldError.pointer}:${fieldError.detail}`}>
                <code className="font-mono text-sm text-fg">{fieldError.pointer}</code> {fieldError.detail}
              </li>
            ))}
          </ul>
        )}
        {problem.request_id && (
          <p className="text-sm text-fg-muted">
            Reference <code className="font-mono text-fg">{problem.request_id}</code>
          </p>
        )}
      </div>
      {actions && <div className="flex flex-wrap gap-3">{actions}</div>}
    </section>
  );
}
