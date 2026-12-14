import { useId } from "react";
import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

import type { CitationEvent } from "@/lib/knowledge/ask-events";
import { placeLine, sourceHref, versionLine } from "@/lib/knowledge/citations";

interface SourceListProps {
  sources: readonly CitationEvent[];
  /** The heading's level: one below the question's. */
  headingLevel: "h3" | "h4";
  /** The heading's words: "Sources", or "Passages that look most relevant" when no answer could be written. */
  title?: string;
}

/**
 * The numbered sources of an answer as cards: the policy, its version and
 * date, where in it the passage is, the passage's opening words and a link
 * that opens the policy at the passage. The numbers match the answer's chips.
 */
export function SourceList({ sources, headingLevel: Heading, title = "Sources" }: SourceListProps) {
  const headingId = useId();
  if (sources.length === 0) {
    return null;
  }
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3">
      <Heading id={headingId} className="font-sans text-sm font-medium text-fg-muted">
        {title}
      </Heading>
      <ol className="grid gap-grout sm:grid-cols-2">
        {sources.map((source, index) => {
          const place = placeLine(source);
          return (
            <li
              key={source.n}
              data-testid="ask-source"
              data-source-n={source.n}
              data-document-id={source.document_id}
              className="enter-tile flex min-w-0 flex-col gap-2 rounded-tile border border-grout bg-surface-1 p-4"
              style={{ "--stagger": Math.min(index, 11) }}
            >
              <div className="flex items-start gap-3">
                <span
                  aria-hidden
                  className="inline-flex size-6 shrink-0 items-center justify-center rounded-[6px] border border-lapis/45 bg-lapis/12 text-xs font-semibold text-fg tabular-nums"
                >
                  {source.n}
                </span>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <p className="font-medium text-fg">
                    <span className="sr-only">Source {source.n}: </span>
                    {source.title}
                  </p>
                  <p className="text-sm text-fg-muted">{versionLine(source)}</p>
                  {place && <p className="text-sm text-fg-muted">{place}</p>}
                </div>
              </div>
              <p className="line-clamp-3 text-sm text-fg">{source.snippet}</p>
              <Link
                href={sourceHref(source)}
                className="mt-auto inline-flex w-fit items-center gap-1 rounded-tile text-sm font-medium text-lapis underline-offset-4 hover:underline"
              >
                Open at passage
                <span className="sr-only"> in {source.title}</span>
                <ArrowUpRight aria-hidden className="size-3.5" />
              </Link>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
