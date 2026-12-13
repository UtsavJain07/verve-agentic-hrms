import type { ReactNode } from "react";
import Link from "next/link";
import { CircleAlert, RotateCw } from "lucide-react";

import { Button } from "@/components/ui/button";

interface CareersProblemProps {
  /** The heading's level: 1 where it stands in for a job's title, 2 under the list's own heading. */
  headingLevel: 1 | 2;
  title: string;
  detail: string;
  /** Where "Try again" leads (the same page, loaded afresh); left out when trying again cannot help. */
  retryHref?: string;
  children?: ReactNode;
}

/**
 * Why a careers page has nothing to show, in words for visitors, with the
 * way on: back to the open jobs, or the same page once more. Plain links, so
 * the page needs no script for them.
 */
export function CareersProblem({ headingLevel, title, detail, retryHref, children }: CareersProblemProps) {
  const Heading = headingLevel === 1 ? "h1" : "h2";
  return (
    <div className="flex flex-col items-start gap-5 rounded-card border border-dashed border-grout-strong px-5 py-6 sm:px-6">
      <div className="flex items-start gap-3">
        <CircleAlert aria-hidden className="mt-1.5 size-5 shrink-0 text-vermilion" />
        <div className="flex flex-col gap-2">
          <Heading className="text-2xl text-fg">{title}</Heading>
          <p className="max-w-prose text-md text-fg-muted">{detail}</p>
        </div>
      </div>
      <div className="flex flex-wrap gap-3">
        {retryHref && (
          <Button asChild>
            <a href={retryHref}>
              <RotateCw aria-hidden />
              Try again
            </a>
          </Button>
        )}
        {children}
        <Button asChild variant="secondary">
          <Link href="/careers">See all open jobs</Link>
        </Button>
      </div>
    </div>
  );
}
