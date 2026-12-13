import type { ReactNode } from "react";

import { stageLabel } from "@/lib/recruiting/stages";
import type { CandidateCard, Stage } from "@/lib/recruiting/types";

import { STAGE_ICONS } from "./stage-badge";

/** What an empty column says, stage by stage. */
const EMPTY: Record<Stage, string> = {
  applied: "No new applications.",
  screening: "No one in screening.",
  interview: "No one interviewing.",
  offer: "No offers under way.",
  hired: "No one hired yet.",
  rejected: "No one rejected.",
  withdrawn: "No one withdrew.",
};

interface PipelineColumnProps {
  stage: Stage;
  cards: readonly CandidateCard[];
  /** Hands the column's element to the board, which measures it and lights it during a drag. */
  register: (stage: Stage, node: HTMLElement | null) => void;
  renderCard: (card: CandidateCard) => ReactNode;
}

/**
 * One stage of the board: its name and count, then its cards. While a card
 * is dragged, the board marks the column: `data-over` lights the one under
 * the pointer, `data-refuses` dims the ones the card may not go to.
 */
export function PipelineColumn({ stage, cards, register, renderCard }: PipelineColumnProps) {
  const headingId = `pipeline-column-${stage}`;
  const Icon = STAGE_ICONS[stage];
  return (
    <section
      ref={(node) => register(stage, node)}
      aria-labelledby={headingId}
      data-testid="pipeline-column"
      data-stage={stage}
      className="group/column relative flex w-[85%] shrink-0 snap-start flex-col gap-3 rounded-card border border-grout bg-surface-1 p-3 transition-opacity duration-ui data-[refuses=true]:opacity-45 md:w-auto md:min-w-52 md:flex-1 motion-reduce:transition-none"
    >
      {/* The drop highlight fades in over the column (opacity only). */}
      <span
        aria-hidden
        className="pointer-events-none absolute inset-0 rounded-[inherit] border-2 border-terracotta bg-terracotta/8 opacity-0 transition-opacity duration-hover group-data-[over=true]/column:opacity-100"
      />
      <div className="relative flex items-center justify-between gap-2">
        <h2 id={headingId} className="flex items-center gap-2 text-md font-medium text-fg">
          <Icon aria-hidden className="size-4 text-fg-muted" />
          {stageLabel(stage)}
        </h2>
        <span className="rounded-chip border border-grout-strong bg-surface-2 px-2 text-xs text-fg tabular-nums">
          {cards.length} <span className="sr-only">{cards.length === 1 ? "candidate" : "candidates"}</span>
        </span>
      </div>
      {cards.length === 0 ? (
        <p className="relative text-sm text-fg-muted">{EMPTY[stage]}</p>
      ) : (
        <ul aria-labelledby={headingId} className="relative flex flex-col gap-2">
          {cards.map((card) => (
            <li key={card.id}>{renderCard(card)}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
