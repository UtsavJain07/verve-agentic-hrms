"use client";

import { useRef } from "react";
import { m } from "motion/react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import { cellName, levelWord, type Cell } from "@/lib/performance/ninebox";
import type { Level, PersonView } from "@/lib/performance/types";

interface Point {
  x: number;
  y: number;
}

interface NineBoxPersonProps {
  person: PersonView;
  /** Where they sit, or null in the unplaced tray. */
  cell: Cell | null;
  /** For someone unplaced: the performance their completed review suggests. */
  suggested?: Level | null;
  /** Called as a drag starts, so the board can measure its cells once. */
  onDragStart: () => void;
  /** The pointer's position on the page as it drags. */
  onDrag: (point: Point) => void;
  /** Where the pointer let go, on the page. */
  onDrop: (point: Point) => void;
  /** Enter, Space or a click without a drag: the keyboard path. */
  onOpenMove: (person: PersonView) => void;
}

/**
 * A person on the 9-box: a tile with their initials and name that can be
 * dragged onto another cell, or pressed to choose one from a list. Their
 * layout id is the same in every cell and in the tray, so when they move the
 * tile glides from where it was dropped to its new place, and the tiles
 * around it close the gap.
 */
export function NineBoxPerson({ person, cell, suggested = null, onDragStart, onDrag, onDrop, onOpenMove }: NineBoxPersonProps) {
  // A drag ends in a click on the tile itself; that click is not a request to open the list.
  const dragged = useRef(false);
  const where = cell ? `In ${cellName(cell)}` : suggested !== null ? `Not placed; review suggests ${levelWord(suggested)} performance` : "Not placed";

  return (
    <>
      <m.button
        type="button"
        layoutId={`ninebox-${person.id}`}
        drag
        dragSnapToOrigin
        dragMomentum={false}
        whileDrag={{ scale: 1.06, zIndex: 30 }}
        onPointerDown={() => {
          dragged.current = false;
        }}
        onDragStart={() => {
          dragged.current = true;
          onDragStart();
        }}
        onDrag={(_event, info) => onDrag(info.point)}
        onDragEnd={(_event, info) => onDrop(info.point)}
        onClick={() => {
          if (dragged.current) {
            dragged.current = false;
            return;
          }
          onOpenMove(person);
        }}
        aria-haspopup="dialog"
        aria-describedby={`ninebox-where-${person.id}`}
        data-testid="ninebox-person"
        data-person-id={person.id}
        className="relative flex max-w-full cursor-grab items-center gap-2 rounded-tile border border-grout-strong bg-surface-2 py-1 pr-2.5 pl-1 text-left text-sm text-fg shadow-glaze active:cursor-grabbing"
      >
        <TileAvatar name={person.name} color={person.tileColor} size="xs" />
        <span className="min-w-0 truncate">{person.name}</span>
      </m.button>
      {/* Hidden, yet read as the button's description: where they are, and how to move them. */}
      <span id={`ninebox-where-${person.id}`} hidden>
        {where}. Press Enter to move.
      </span>
    </>
  );
}

/** A person the viewer may not move (the API says so): the same tile, without dragging or a button. */
export function NineBoxPersonStatic({ person }: { person: PersonView }) {
  return (
    <span className="flex max-w-full items-center gap-2 rounded-tile border border-grout bg-surface-2 py-1 pr-2.5 pl-1 text-sm text-fg" data-testid="ninebox-person" data-person-id={person.id}>
      <TileAvatar name={person.name} color={person.tileColor} size="xs" />
      <span className="min-w-0 truncate">{person.name}</span>
    </span>
  );
}
