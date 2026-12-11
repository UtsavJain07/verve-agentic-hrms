import { CircleAlert, RotateCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { describeFailure } from "@/lib/problem-messages";
import { cn } from "@/lib/utils";

interface InlineProblemProps {
  /** What a request threw. */
  error: unknown;
  /** Offers "Try again" when given. */
  onRetry?: () => void;
  className?: string;
}

/**
 * A failure inside one part of a page, in plain words, with a way to try
 * again. The rest of the page keeps working around it.
 */
export function InlineProblem({ error, onRetry, className }: InlineProblemProps) {
  const { title, detail } = describeFailure(error);
  return (
    <div role="alert" className={cn("flex flex-col items-start gap-3 rounded-tile border border-vermilion/45 bg-vermilion/10 px-4 py-3", className)}>
      <p className="flex items-start gap-2.5 text-md text-fg">
        <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
        <span>
          <span className="font-medium">{title}.</span> {detail}
        </span>
      </p>
      {onRetry && (
        <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
          <RotateCw aria-hidden />
          Try again
        </Button>
      )}
    </div>
  );
}
