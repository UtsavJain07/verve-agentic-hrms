import type { CSSProperties } from "react";

import { formatCount } from "@/lib/knowledge/labels";
import type { ChunkView } from "@/lib/knowledge/types";
import { cn } from "@/lib/utils";

interface PassageCardProps {
  id: string;
  chunk: ChunkView;
  /** How many passages the version has. */
  total: number;
  /** The passage before, when this one starts with that one's last sentence. */
  repeatsFrom?: ChunkView;
  className?: string;
  style?: CSSProperties;
}

/**
 * What search knows of one passage: the header it is embedded under (the
 * policy, its version and date, and the sections above it), its size in
 * tokens, and its page. The passage's number points at it with
 * aria-describedby while it shows.
 */
export function PassageCard({ id, chunk, total, repeatsFrom, className, style }: PassageCardProps) {
  return (
    <div
      id={id}
      role="tooltip"
      className={cn("flex flex-col gap-1.5 rounded-tile border border-grout-strong bg-surface-2 p-3 text-sm shadow-glaze", className)}
      style={style}
      data-testid="passage-card"
    >
      <p className="eyebrow">
        Passage {chunk.ordinal + 1} of {formatCount(total)}
      </p>
      <p className="text-fg">{chunk.header}</p>
      <p className="text-fg-muted tabular-nums">
        {formatCount(chunk.tokenCount)} {chunk.tokenCount === 1 ? "token" : "tokens"}
        {chunk.page !== null && ` · page ${chunk.page}`}
      </p>
      {repeatsFrom && <p className="text-fg-muted">Starts with the last sentence of passage {repeatsFrom.ordinal + 1} (hatched), so neither loses its context.</p>}
      {chunk.leadChars > 0 && <p className="text-fg-muted">Starts with the table&apos;s header row again (underlined), so its rows keep their column names.</p>}
      {!chunk.embedded && <p className="text-marigold">No vector yet: keyword search finds it until the embeddings finish.</p>}
    </div>
  );
}
