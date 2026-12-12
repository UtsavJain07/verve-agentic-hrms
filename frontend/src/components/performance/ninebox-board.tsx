"use client";

import { useRef, useState } from "react";
import { LazyMotion, MotionConfig } from "motion/react";
import { Inbox } from "lucide-react";

import { springs } from "@/components/motion/presets";
import {
  GRID_CELLS,
  cellAtPoint,
  cellKey,
  cellName,
  cellOf,
  cellTitle,
  moveAnnouncement,
  peopleIn,
  sameCell,
  unplacedPeople,
  type Cell,
  type CellBox,
} from "@/lib/performance/ninebox";
import type { Level, NineBoxBoard as Board, PersonView } from "@/lib/performance/types";
import { cn } from "@/lib/utils";

import { MoveDialog } from "./move-dialog";
import { NineBoxPerson, NineBoxPersonStatic } from "./ninebox-person";

/* Dragging and layout animation come with the larger feature set, fetched once this view is on screen. */
const loadDragFeatures = () => import("@/components/motion/drag-features").then((module) => module.default);

/** Cells tinted from "needs support" (warm) to "star" (green); the names say the same in words. */
const TINTS: Record<number, string> = {
  2: "bg-vermilion/8",
  3: "bg-marigold/8",
  4: "bg-surface-1",
  5: "bg-jade/6",
  6: "bg-jade/12",
};

interface NineBoxBoardProps {
  /** Who sits where; each person says whether the viewer may move them. */
  board: Board;
  /** Moves someone: the page changes the board at once and puts it back if the API refuses. */
  onMove: (person: PersonView, to: Cell) => void;
}

interface Moving {
  person: PersonView;
  from: Cell | null;
  suggested: Level | null;
}

/**
 * The 9-box: performance across, potential up, every cell named in words.
 * People are dragged from cell to cell (or from the unplaced tray), or moved
 * with the keyboard through a list of the cells; either way a polite
 * announcement says where they went. Drops settle on the snappy spring.
 */
export function NineBoxBoard({ board, onMove }: NineBoxBoardProps) {
  const cellNodes = useRef(new Map<string, HTMLElement>());
  const boxes = useRef<CellBox[]>([]);
  const overKey = useRef<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const [message, setMessage] = useState("");
  const [moving, setMoving] = useState<Moving | null>(null);
  const unplaced = unplacedPeople(board);

  /** The cells' boxes on the page, measured once per drag. */
  function measure() {
    boxes.current = GRID_CELLS.flatMap((cell) => {
      const node = cellNodes.current.get(cellKey(cell));
      if (!node) {
        return [];
      }
      const rect = node.getBoundingClientRect();
      return [{ cell, left: rect.left + window.scrollX, top: rect.top + window.scrollY, right: rect.right + window.scrollX, bottom: rect.bottom + window.scrollY }];
    });
  }

  /** Lights the cell under a drag. Written to the DOM, so dragging re-renders nothing. */
  function highlight(cell: Cell | null) {
    const key = cell ? cellKey(cell) : null;
    if (key === overKey.current) {
      return;
    }
    if (overKey.current) {
      cellNodes.current.get(overKey.current)?.removeAttribute("data-over");
    }
    if (key) {
      cellNodes.current.get(key)?.setAttribute("data-over", "true");
    }
    overKey.current = key;
  }

  function move(person: PersonView, to: Cell) {
    const from = cellOf(board, person.id);
    if (from !== null && sameCell(from, to)) {
      return;
    }
    onMove(person, to);
    setMessage(moveAnnouncement(person.name, to));
  }

  function drop(person: PersonView, point: { x: number; y: number }) {
    highlight(null);
    const to = cellAtPoint(boxes.current, point);
    if (to !== null) {
      move(person, to);
    }
  }

  function focusPerson(personId: string) {
    // The tile is drawn anew in its new cell, so it is found again once the move has rendered.
    requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`button[data-person-id="${personId}"]`)?.focus());
  }

  function person(personView: PersonView, cell: Cell | null, canPlace: boolean, suggested: Level | null = null) {
    if (!canPlace) {
      return <NineBoxPersonStatic person={personView} />;
    }
    return (
      <NineBoxPerson
        person={personView}
        cell={cell}
        suggested={suggested}
        onDragStart={measure}
        onDrag={(point) => highlight(cellAtPoint(boxes.current, point))}
        onDrop={(point) => drop(personView, point)}
        onOpenMove={() => setMoving({ person: personView, from: cell, suggested })}
      />
    );
  }

  return (
    <LazyMotion features={loadDragFeatures} strict>
      <MotionConfig reducedMotion="user" transition={springs.snappy}>
        <div ref={root} className="flex flex-col gap-6" data-testid="ninebox">
          <div className="grid gap-3 sm:grid-cols-[auto_minmax(0,1fr)]">
            <p aria-hidden className="hidden items-center justify-center text-sm text-fg-muted [writing-mode:vertical-rl] sm:flex sm:rotate-180">
              Potential: low to high ↑
            </p>
            <div className="grid gap-grout sm:grid-cols-3">
              {GRID_CELLS.map((cell) => {
                const key = cellKey(cell);
                const people = peopleIn(board, cell);
                const headingId = `ninebox-cell-${key}`;
                return (
                  <section
                    key={key}
                    ref={(node) => {
                      if (node) {
                        cellNodes.current.set(key, node);
                      } else {
                        cellNodes.current.delete(key);
                      }
                    }}
                    aria-labelledby={headingId}
                    data-testid="ninebox-cell"
                    data-cell={key}
                    className={cn("group/cell relative flex min-h-36 flex-col gap-3 rounded-card border border-grout p-3", TINTS[cell.performance + cell.potential])}
                  >
                    {/* The drop highlight fades in over the cell (opacity only). */}
                    <span
                      aria-hidden
                      className="pointer-events-none absolute inset-0 rounded-[inherit] border-2 border-terracotta bg-terracotta/8 opacity-0 transition-opacity duration-hover group-data-[over=true]/cell:opacity-100"
                    />
                    <div className="relative flex items-start justify-between gap-2">
                      <h2 id={headingId} className="flex flex-col">
                        <span className="text-md font-medium text-fg">{cellTitle(cell)}</span>{" "}
                        <span className="text-xs text-fg-muted">{cellName(cell)}</span>
                      </h2>
                      <span className="rounded-chip border border-grout-strong bg-surface-2 px-2 text-xs text-fg tabular-nums">
                        {people.length} <span className="sr-only">{people.length === 1 ? "person" : "people"}</span>
                      </span>
                    </div>
                    {people.length > 0 && (
                      <ul aria-labelledby={headingId} className="relative flex flex-wrap gap-1.5">
                        {people.map((placement) => (
                          <li key={placement.person.id} className="max-w-full">
                            {person(placement.person, cell, placement.canPlace)}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                );
              })}
            </div>
            <span aria-hidden className="hidden sm:block" />
            <p aria-hidden className="hidden text-center text-sm text-fg-muted sm:block">
              Performance: low to high →
            </p>
          </div>

          <section aria-labelledby="unplaced-heading" className="flex flex-col gap-3 rounded-card border border-dashed border-grout-strong p-4" data-testid="ninebox-unplaced">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 id="unplaced-heading" className="text-lg text-fg">
                Unplaced <span className="text-md text-fg-muted tabular-nums">({unplaced.length})</span>
              </h2>
              {unplaced.some((candidate) => candidate.canPlace) && (
                <p className="text-sm text-fg-muted">Drag someone onto a cell, or choose them and press Enter.</p>
              )}
            </div>
            {unplaced.length === 0 ? (
              <p className="flex items-center gap-2 text-md text-fg-muted">
                <Inbox aria-hidden className="size-4" />
                Everyone here has a place.
              </p>
            ) : (
              <ul aria-labelledby="unplaced-heading" className="flex flex-wrap gap-1.5">
                {unplaced.map((candidate) => (
                  <li key={candidate.person.id} className="max-w-full">
                    {person(candidate.person, null, candidate.canPlace, candidate.suggested)}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <p role="status" className="sr-only" data-testid="ninebox-announcement">
            {message}
          </p>

          {moving && (
            <MoveDialog
              person={moving.person}
              from={moving.from}
              suggested={moving.suggested}
              onChoose={(cell) => {
                move(moving.person, cell);
                setMoving(null);
              }}
              onClose={() => setMoving(null)}
              onClosed={() => focusPerson(moving.person.id)}
            />
          )}
        </div>
      </MotionConfig>
    </LazyMotion>
  );
}
