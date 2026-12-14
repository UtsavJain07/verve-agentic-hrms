import { useId } from "react";

import { barShare, emptyStageText, stageHits, type SearchExplain, type Stage } from "@/lib/knowledge/search";

import { HitRow } from "./hit-row";

interface StageColumnProps {
  explain: SearchExplain;
  stage: Stage;
  tags: ReadonlyMap<string, string>;
  picked: ReadonlySet<string>;
}

/** One stage's list, best first, its scores scaled to the column. */
export function StageColumn({ explain, stage, tags, picked }: StageColumnProps) {
  const headingId = useId();
  const hits = stageHits(explain, stage.id);
  const scores = hits.map((hit) => hit.score);
  return (
    <section data-testid="playground-stage" data-stage={stage.id} aria-labelledby={headingId} className="flex min-w-0 flex-col gap-3">
      <header className="flex flex-col gap-0.5">
        <h3 id={headingId} className="flex items-baseline gap-2 text-base text-fg">
          {stage.label}
          <span className="text-sm text-fg-muted tabular-nums">{hits.length}</span>
        </h3>
        <p className="text-xs text-fg-muted">{stage.detail}</p>
      </header>
      {hits.length === 0 ? (
        <p className="rounded-tile border border-dashed border-grout-strong p-3 text-sm text-fg-muted">{emptyStageText(explain, stage.id)}</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {hits.map((hit) => (
            <HitRow
              key={hit.chunk_id}
              hit={hit}
              tag={tags.get(hit.chunk_id) ?? "?"}
              share={barShare(hit.score, scores)}
              picked={picked.has(hit.chunk_id)}
            />
          ))}
        </ol>
      )}
    </section>
  );
}
