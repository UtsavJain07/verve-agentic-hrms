import Link from "next/link";
import { ArrowUpRight } from "lucide-react";

import { passageHref } from "@/lib/knowledge/passage-url";
import { formatScore, hitPlace, type StageHit } from "@/lib/knowledge/search";
import { cn } from "@/lib/utils";

/** A score as a bar scaled to its column, growing out of its baseline. */
export function ScoreBar({ share, stagger }: { share: number; stagger: number }) {
  return (
    <span aria-hidden className="block h-1.5 w-full overflow-hidden rounded-chip bg-fg/8">
      <span className="grow-bar block h-full rounded-chip bg-lapis" style={{ width: `${Math.round(share * 1000) / 10}%`, "--stagger": Math.min(stagger, 11) }} />
    </span>
  );
}

/** The tag that follows one passage across the columns. */
export function PassageTag({ tag, picked }: { tag: string; picked: boolean }) {
  return (
    <span
      className={cn(
        "inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-[6px] border px-1 font-mono text-xs font-semibold tabular-nums",
        picked ? "border-lapis/55 bg-lapis/15 text-fg" : "border-grout-strong text-fg-muted",
      )}
    >
      {tag}
    </span>
  );
}

interface HitRowProps {
  hit: StageHit;
  tag: string;
  share: number;
  /** One of the passages an answer would cite. */
  picked: boolean;
}

/** One passage in a column: its rank, tag, score and bar, its opening words and a link to it. */
export function HitRow({ hit, tag, share, picked }: HitRowProps) {
  return (
    <li
      data-testid="playground-hit"
      data-chunk-id={hit.chunk_id}
      data-picked={picked ? "true" : undefined}
      className={cn("flex flex-col gap-1.5 rounded-tile border p-3", picked ? "border-lapis/40 bg-lapis/6" : "border-grout bg-surface-1")}
    >
      <div className="flex items-center gap-2 text-sm">
        <span className="w-6 shrink-0 text-fg-muted tabular-nums">
          <span className="sr-only">Rank </span>
          {hit.rank}
        </span>
        <span className="sr-only">, passage </span>
        <PassageTag tag={tag} picked={picked} />
        {picked && <span className="sr-only">, picked for the answer</span>}
        {hit.capped && <span className="sr-only">, passed over for the section cap</span>}
        <span className="ml-auto font-mono text-xs text-fg tabular-nums">
          <span className="sr-only">, score </span>
          {formatScore(hit.score)}
        </span>
      </div>
      <ScoreBar share={share} stagger={hit.rank - 1} />
      <p className="text-xs text-fg-muted">{hitPlace(hit)}</p>
      <p className="line-clamp-3 text-sm text-fg">{hit.snippet}</p>
      <Link
        href={passageHref({ documentId: hit.document_id, versionId: hit.version_id, chunkId: hit.chunk_id, highlight: null })}
        className="inline-flex w-fit items-center gap-1 text-xs text-fg-muted underline-offset-4 hover:text-fg hover:underline"
      >
        Open passage
        <span className="sr-only"> {tag}</span>
        <ArrowUpRight aria-hidden className="size-3.5" />
      </Link>
    </li>
  );
}
