import type { ReactNode } from "react";
import Link from "next/link";
import { CircleX, EyeOff, RotateCw, SearchX, TriangleAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { ProblemMessage } from "@/lib/problem-messages";

/** What the answer had to do without, each with its own marigold banner. */
export type DegradedKind = "keyword-only" | "unranked" | "no-model";

const DEGRADED_WORDS: Record<Exclude<DegradedKind, "no-model">, { title: string; detail: string }> = {
  "keyword-only": {
    title: "Searched by keywords only",
    detail: "Search by meaning is unavailable right now, so passages that say the same thing in other words may be missed.",
  },
  unranked: {
    title: "Ranked without the reranker",
    detail: "The passages keep the order the two searches agreed on, and each sentence was checked by the words it shares with its sources.",
  },
};

/** The words of the banner shown when no model could write the answer, when the API sent none. */
const NO_MODEL_FALLBACK = "Vera can't write an answer right now. These passages look most relevant:";

function Banner({ kind, children }: { kind: DegradedKind; children: ReactNode }) {
  return (
    <div data-testid="ask-degraded" data-kind={kind} className="flex items-start gap-2.5 rounded-tile border border-marigold/45 bg-marigold/12 px-4 py-3 text-md text-fg">
      <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
      <div className="flex flex-col gap-0.5">{children}</div>
    </div>
  );
}

/** A banner for searching or ranking that was worked around. */
export function DegradedBanner({ kind }: { kind: Exclude<DegradedKind, "no-model"> }) {
  const words = DEGRADED_WORDS[kind];
  return (
    <Banner kind={kind}>
      <p className="font-medium">{words.title}</p>
      <p className="text-fg-muted">{words.detail}</p>
    </Banner>
  );
}

/** No model could write the answer: the API's words for why, then the passages stand in for it. */
export function NoModelBanner({ message }: { message: string | null }) {
  return (
    <Banner kind="no-model">
      <p>{message ?? NO_MODEL_FALLBACK}</p>
    </Banner>
  );
}

/** Says that sentences were held back because their sources did not bear them out. */
export function WithheldNote({ note }: { note: string }) {
  return (
    <p data-testid="ask-withheld" className="flex items-start gap-2 text-sm text-fg-muted">
      <EyeOff aria-hidden className="mt-0.5 size-4 shrink-0" />
      {note}
    </p>
  );
}

/**
 * The honest "not covered" answer, worded by the API and the same every
 * time, whatever exists that the person cannot read: a calm card, never an
 * error, with the way to the policies the person can read.
 */
export function AbstentionCard({ message }: { message: string }) {
  return (
    <div data-testid="ask-abstention" className="flex items-start gap-3 rounded-card border border-grout-strong bg-surface-1 p-5">
      <SearchX aria-hidden className="mt-0.5 size-5 shrink-0 text-fg-muted" />
      <div className="flex flex-col gap-3">
        <p className="text-base text-fg">{message}</p>
        <Button asChild variant="secondary" size="sm" className="w-fit">
          <Link href="/app/knowledge">Browse the policies</Link>
        </Button>
      </div>
    </div>
  );
}

/** An answer that could not be asked for, or broke off: why, and a way to ask again. */
export function FailureNote({ failure, onRetry }: { failure: ProblemMessage; onRetry?: () => void }) {
  return (
    <div data-testid="ask-failure" className="flex flex-col items-start gap-3 rounded-tile border border-vermilion/45 bg-vermilion/10 px-4 py-3">
      <p className="flex items-start gap-2.5 text-md text-fg">
        <CircleX aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
        <span>
          <span className="font-medium">{failure.title}.</span> {failure.detail}
        </span>
      </p>
      {onRetry && (
        <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
          <RotateCw aria-hidden />
          Ask again
        </Button>
      )}
    </div>
  );
}
