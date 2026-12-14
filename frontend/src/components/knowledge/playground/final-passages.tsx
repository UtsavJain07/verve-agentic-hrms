import { useId } from "react";
import Link from "next/link";
import { Scissors } from "lucide-react";

import { passageHref } from "@/lib/knowledge/passage-url";
import { finalRows, formatScore, hitPlace, type SearchExplain } from "@/lib/knowledge/search";
import { cn } from "@/lib/utils";

import { PassageTag } from "./hit-row";

/**
 * The passages an answer would cite, numbered as its sources would be, with
 * any passed over for the section cap (two per section) marked where they
 * fell.
 */
export function FinalPassages({ explain, tags }: { explain: SearchExplain; tags: ReadonlyMap<string, string> }) {
  const headingId = useId();
  const rows = finalRows(explain);
  return (
    <section data-testid="playground-final" aria-labelledby={headingId} className="flex flex-col gap-3">
      <header className="flex flex-col gap-0.5">
        <h2 id={headingId} className="text-xl text-fg">
          The final five
        </h2>
        <p className="text-sm text-fg-muted">What an answer would cite, at most two passages from any one section.</p>
      </header>
      {rows.length === 0 ? (
        <p className="text-md text-fg-muted">No passage would be cited.</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {rows.map(({ hit, place, capped }) => {
            const tag = tags.get(hit.chunk_id) ?? "?";
            return (
              <li
                key={hit.chunk_id}
                data-testid="playground-final-row"
                data-capped={capped ? "true" : undefined}
                className={cn(
                  "grid grid-cols-[2rem_auto_1fr_auto] items-start gap-3 rounded-tile border p-3",
                  capped ? "border-dashed border-grout-strong" : "border-grout bg-surface-1",
                )}
              >
                <span className="pt-0.5 text-sm font-semibold text-fg tabular-nums">
                  {place === null ? <span className="sr-only">Passed over</span> : <span>[{place}]</span>}
                </span>
                <PassageTag tag={tag} picked={!capped} />
                <div className="flex min-w-0 flex-col gap-1">
                  <p className="text-xs text-fg-muted">{hitPlace(hit)}</p>
                  <p className={cn("line-clamp-2 text-sm", capped ? "text-fg-muted" : "text-fg")}>{hit.snippet}</p>
                  {capped && (
                    <p className="flex items-center gap-1.5 text-xs text-marigold">
                      <Scissors aria-hidden className="size-3.5" />
                      Passed over: two passages of its section were chosen already
                    </p>
                  )}
                  <Link
                    href={passageHref({ documentId: hit.document_id, versionId: hit.version_id, chunkId: hit.chunk_id, highlight: null })}
                    className="w-fit text-xs text-fg-muted underline-offset-4 hover:text-fg hover:underline"
                  >
                    Open passage<span className="sr-only"> {tag}</span>
                  </Link>
                </div>
                <span className="font-mono text-xs text-fg tabular-nums">
                  <span className="sr-only">Rank {hit.rank}, score </span>
                  {formatScore(hit.score)}
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
