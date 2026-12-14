"use client";

import { useId, useRef, useState, type FocusEvent, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";

import { documentModel, tableSpans, visibleRuns, type BlockModel, type HeadingTag, type ListItemModel } from "@/lib/knowledge/blocks";
import { chunkHue, leadRanges, overlayLayout, piecesIn, type OverlayLayout, type Segment } from "@/lib/knowledge/overlay";
import type { ChunkView, TextRange, VersionContentView } from "@/lib/knowledge/types";
import { cn } from "@/lib/utils";

import { PassageCard } from "./passage-card";
import styles from "./viewer.module.css";

interface DocumentBodyProps {
  content: VersionContentView;
  /** The version's passages while the overlay is on; null while it is off. */
  chunks: readonly ChunkView[] | null;
  /** The span a link to a passage asks to mark, in string indices; null for none. */
  highlight: TextRange | null;
  /** The id of the cited span's first mark, so the page can scroll to it and move focus there. */
  citedId?: string;
  className?: string;
}

const HEADING_CLASS: Record<HeadingTag, string> = {
  h2: "mt-8 text-2xl text-fg first:mt-0",
  h3: "mt-6 text-xl text-fg first:mt-0",
  h4: "mt-5 text-lg font-medium text-fg first:mt-0",
  h5: "mt-4 font-medium text-fg first:mt-0",
  h6: "mt-4 text-sm font-medium tracking-wide text-fg-muted uppercase first:mt-0",
};

// Full class strings, so Tailwind can find them when it scans the source.
const DEPTH_CLASS = ["", "ml-5", "ml-10", "ml-15"] as const;

function hueOf(chunk: ChunkView | undefined): string {
  return `var(--dept-${chunkHue(chunk?.ordinal ?? 0) + 1})`;
}

interface Drawing {
  text: string;
  layout: OverlayLayout;
  chunks: readonly ChunkView[];
  /** The passages whose ordinal tile goes at each position. */
  tilesAt: Map<number, number[]>;
  citedId?: string;
  cardFor: number | null;
  cardId: string;
}

/** Where each passage's ordinal tile goes, by position in the text. */
function tilePositions(layout: OverlayLayout): Map<number, number[]> {
  const positions = new Map<number, number[]>();
  layout.tileAt.forEach((at, index) => {
    if (at !== null) {
      positions.set(at, [...(positions.get(at) ?? []), index]);
    }
  });
  return positions;
}

/** The text of one run, a piece at a time, each piece marked as the passages and the citation over it ask. */
function Pieces({ run, drawing }: { run: TextRange; drawing: Drawing }) {
  const { text, layout, chunks, tilesAt } = drawing;
  return piecesIn(layout.segments, run).map((piece) => {
    const tiles = tilesAt.get(piece.start) ?? [];
    return (
      <Piece key={piece.start} piece={piece} drawing={drawing}>
        {tiles.map((index) => (
          <OrdinalTile key={index} chunk={chunks[index]} index={index} described={drawing.cardFor === index ? drawing.cardId : undefined} />
        ))}
        {text.slice(piece.start, piece.end)}
      </Piece>
    );
  });
}

function Piece({ piece, drawing, children }: { piece: Segment; drawing: Drawing; children: ReactNode }) {
  const { chunks, layout } = drawing;
  let body = children;
  if (piece.highlighted) {
    const first = piece.start === layout.highlightAt;
    body = first ? (
      <mark id={drawing.citedId} className={styles.cited} role="region" aria-label="Cited passage" tabIndex={-1} data-testid="cited-passage">
        {body}
      </mark>
    ) : (
      <mark className={styles.cited}>{body}</mark>
    );
  }
  if (piece.chunks.length === 0 && piece.repeats.length === 0) {
    return body;
  }
  const first = chunks[piece.chunks[0] ?? -1];
  const last = chunks[piece.chunks.at(-1) ?? -1];
  const repeat = chunks[piece.repeats[0] ?? -1];
  const shown = piece.chunks.at(-1) ?? piece.repeats[0] ?? null;
  return (
    <span
      className={cn(piece.chunks.length > 0 && styles.chunk, piece.chunks.length > 1 && styles.overlap, repeat && styles.repeat)}
      style={{ "--chunk-hue": hueOf(first), "--chunk-hue-next": hueOf(last), "--repeat-hue": hueOf(repeat) }}
      data-chunks={piece.chunks.map((index) => chunks[index]?.ordinal).join(" ")}
      data-repeats={piece.repeats.length > 0 ? piece.repeats.map((index) => chunks[index]?.ordinal).join(" ") : undefined}
      data-card={shown ?? undefined}
    >
      {body}
    </span>
  );
}

/** A passage's number at its start: a button, so the keyboard reaches its card as a pointer does. */
function OrdinalTile({ chunk, index, described }: { chunk: ChunkView | undefined; index: number; described: string | undefined }) {
  if (chunk === undefined) {
    return null;
  }
  return (
    <button
      type="button"
      className={styles.ordinal}
      style={{ "--chunk-hue": hueOf(chunk) }}
      data-card={index}
      aria-label={`Passage ${chunk.ordinal + 1}`}
      aria-describedby={described}
      data-testid="passage-tile"
    >
      {chunk.ordinal + 1}
    </button>
  );
}

function ListItem({ item, drawing }: { item: ListItemModel; drawing: Drawing }) {
  return (
    <li className={cn("flex gap-2.5", DEPTH_CLASS[Math.min(item.depth, DEPTH_CLASS.length - 1)])}>
      {item.number === null ? (
        <span aria-hidden className="mt-[0.6em] size-1.5 shrink-0 rounded-[2px] bg-terracotta" />
      ) : (
        <span className="shrink-0 text-fg-muted tabular-nums">{item.number}</span>
      )}
      <span className="min-w-0">
        <Pieces run={item.run} drawing={drawing} />
      </span>
    </li>
  );
}

function Block({ block, drawing }: { block: BlockModel; drawing: Drawing }) {
  switch (block.kind) {
    case "heading": {
      const Heading = block.tag;
      return (
        <Heading className={HEADING_CLASS[block.tag]}>
          <Pieces run={block.run} drawing={drawing} />
        </Heading>
      );
    }
    case "paragraph":
      return (
        <p>
          <Pieces run={block.run} drawing={drawing} />
        </p>
      );
    case "list":
      return (
        <ul className="flex flex-col gap-1.5">
          {block.items.map((item) => (
            <ListItem key={item.key} item={item} drawing={drawing} />
          ))}
        </ul>
      );
    case "table": {
      const blank = (row: TextRange[]) => Array.from({ length: block.columns - row.length }, (_, index) => index);
      return (
        <table className="w-full table-auto border-collapse text-sm">
          <thead>
            <tr className="border-b border-grout-strong">
              {block.head.map((cell) => (
                <th key={cell.start} scope="col" className="px-3 py-2 text-left font-medium break-words text-fg">
                  <Pieces run={cell} drawing={drawing} />
                </th>
              ))}
              {blank(block.head).map((index) => (
                <td key={`blank-${index}`} />
              ))}
            </tr>
          </thead>
          <tbody>
            {block.body.map((row) => (
              <tr key={row[0]?.start ?? 0} className="border-b border-grout">
                {row.map((cell) => (
                  <td key={cell.start} className="px-3 py-2 align-top break-words">
                    <Pieces run={cell} drawing={drawing} />
                  </td>
                ))}
                {blank(row).map((index) => (
                  <td key={`blank-${index}`} />
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
  }
}

/** Whether the passage at `index` starts with the sentence that ends the one before it. */
function repeatsFrom(layout: OverlayLayout, index: number): boolean {
  return index > 0 && layout.segments.some((segment) => segment.chunks.includes(index - 1) && segment.chunks.includes(index));
}

/** Where the card goes, inside the body: under what it describes, kept within the body's width. */
interface CardPlace {
  index: number;
  top: number;
  left: number;
}

const CARD_WIDTH = 288;

/**
 * A version's text as its blocks lay it out: headings, paragraphs, lists
 * and tables, every character in its place. With the passages given, each
 * passage's span is tinted in its own hue with its number at the start, the
 * sentence two passages share is hatched, and pointing at a passage or
 * tabbing to its number shows what search knows of it. A cited span glows,
 * and its first mark is the "Cited passage" region the page focuses.
 */
export function DocumentBody({ content, chunks, highlight, citedId, className }: DocumentBodyProps) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const cardId = useId();
  const [card, setCard] = useState<CardPlace | null>(null);

  const model = documentModel(content);
  const leads = chunks === null ? [] : leadRanges(chunks, tableSpans(model));
  const layout = overlayLayout(content.text.length, visibleRuns(model), chunks, highlight, leads);
  const shownChunks = chunks ?? [];
  const drawing: Drawing = { text: content.text, layout, chunks: shownChunks, tilesAt: tilePositions(layout), citedId, cardFor: card?.index ?? null, cardId };

  function placeCard(target: EventTarget | null) {
    const element = target instanceof Element ? target.closest<HTMLElement>("[data-card]") : null;
    const body = bodyRef.current;
    if (element === null || body === null || chunks === null) {
      setCard(null);
      return;
    }
    const index = Number(element.dataset.card);
    if (card?.index === index) {
      return;
    }
    const bounds = body.getBoundingClientRect();
    const rect = element.getBoundingClientRect();
    const left = Math.max(0, Math.min(rect.left - bounds.left, bounds.width - CARD_WIDTH));
    setCard({ index, top: rect.bottom - bounds.top + 6, left });
  }

  function handleFocus(event: FocusEvent<HTMLDivElement>) {
    placeCard(event.target);
  }

  function handleBlur(event: FocusEvent<HTMLDivElement>) {
    if (!(event.relatedTarget instanceof Element && event.relatedTarget.closest("button[data-card]"))) {
      setCard(null);
    }
  }

  function handlePointer(event: MouseEvent<HTMLDivElement>) {
    // Moving onto the card itself keeps it open, so its words can be selected.
    if (!(event.target instanceof Element && event.target.closest("[role='tooltip']"))) {
      placeCard(event.target);
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape" && card !== null) {
      event.stopPropagation();
      setCard(null);
    }
  }

  const cardChunk = card === null ? undefined : shownChunks[card.index];
  return (
    <div
      ref={bodyRef}
      className={cn("relative flex flex-col gap-3 leading-relaxed break-words text-fg", className)}
      data-testid="document-body"
      data-overlay={chunks !== null}
      onFocus={handleFocus}
      onBlur={handleBlur}
      onMouseOver={handlePointer}
      onMouseLeave={() => setCard(null)}
      onKeyDown={handleKeyDown}
    >
      {model.map((block) => (
        <Block key={block.key} block={block} drawing={drawing} />
      ))}
      {card !== null && cardChunk !== undefined && (
        <PassageCard
          id={cardId}
          chunk={cardChunk}
          total={shownChunks.length}
          repeatsFrom={repeatsFrom(layout, card.index) ? shownChunks[card.index - 1] : undefined}
          className={cn(styles.card, "absolute z-20")}
          style={{ top: card.top, left: card.left, width: CARD_WIDTH }}
        />
      )}
    </div>
  );
}
