import type { Candidate, Level, NineBoxBoard, Placement } from "./types";

/*
 * The 9-box: performance across (low to high, left to right) and potential
 * up (low to high, bottom to top). Cells are named in words everywhere (on
 * the grid, in the keyboard dialog and in what screen readers hear), so
 * where someone sits never depends on reading a position or a colour.
 */

export interface Cell {
  performance: Level;
  potential: Level;
}

export const LEVELS: readonly Level[] = [1, 2, 3];

const PERFORMANCE_WORDS: Record<Level, string> = { 1: "Low performer", 2: "Moderate performer", 3: "High performer" };
const POTENTIAL_WORDS: Record<Level, string> = { 1: "low potential", 2: "moderate potential", 3: "high potential" };
const LEVEL_WORDS: Record<Level, string> = { 1: "low", 2: "moderate", 3: "high" };

/** Short titles for the cells, as calibration meetings tend to call them. */
const CELL_TITLES: Record<string, string> = {
  "3-3": "Star",
  "2-3": "Emerging talent",
  "1-3": "Rough diamond",
  "3-2": "Key player",
  "2-2": "Core player",
  "1-2": "Inconsistent player",
  "3-1": "Trusted professional",
  "2-1": "Solid contributor",
  "1-1": "Needs support",
};

export function cellKey(cell: Cell): string {
  return `${cell.performance}-${cell.potential}`;
}

/** "High performer, high potential": the cell's full name, as the live region says it. */
export function cellName(cell: Cell): string {
  return `${PERFORMANCE_WORDS[cell.performance]}, ${POTENTIAL_WORDS[cell.potential]}`;
}

/** "Star": the cell's short title. */
export function cellTitle(cell: Cell): string {
  return CELL_TITLES[cellKey(cell)] ?? cellName(cell);
}

/** "low", "moderate", "high". */
export function levelWord(level: Level): string {
  return LEVEL_WORDS[level];
}

/** The nine cells in reading order, as the grid draws them: high potential first, low performance on the left. */
export const GRID_CELLS: readonly Cell[] = [3, 2, 1].flatMap((potential) =>
  LEVELS.map((performance) => ({ performance, potential: potential as Level })),
);

export function sameCell(a: Cell, b: Cell): boolean {
  return a.performance === b.performance && a.potential === b.potential;
}

const byName = (a: { person: { name: string } }, b: { person: { name: string } }) => a.person.name.localeCompare(b.person.name);

/** The people in `cell`, by name, so the order never depends on who moved last. */
export function peopleIn(board: NineBoxBoard, cell: Cell): Placement[] {
  return board.placed.filter((placement) => sameCell(placement, cell)).sort(byName);
}

/** The people not yet placed, by name. */
export function unplacedPeople(board: NineBoxBoard): Candidate[] {
  return [...board.unplaced].sort(byName);
}

/** Where `personId` sits now, or null while they are unplaced (or not on this board). */
export function cellOf(board: NineBoxBoard, personId: string): Cell | null {
  const placement = board.placed.find((candidate) => candidate.person.id === personId);
  return placement ? { performance: placement.performance, potential: placement.potential } : null;
}

/**
 * The board with `personId` moved to `to`. An unplaced person becomes placed,
 * with no version yet (their first placement needs no If-Match). Moving
 * someone to the cell they are in, or someone not on the board, changes
 * nothing.
 */
export function moveOnBoard(board: NineBoxBoard, personId: string, to: Cell): NineBoxBoard {
  const placement = board.placed.find((candidate) => candidate.person.id === personId);
  if (placement) {
    if (sameCell(placement, to)) {
      return board;
    }
    return {
      ...board,
      placed: board.placed.map((candidate) => (candidate === placement ? { ...candidate, performance: to.performance, potential: to.potential } : candidate)),
    };
  }
  const candidate = board.unplaced.find((person) => person.person.id === personId);
  if (!candidate) {
    return board;
  }
  return {
    placed: [...board.placed, { person: candidate.person, performance: to.performance, potential: to.potential, version: null, canPlace: candidate.canPlace }],
    unplaced: board.unplaced.filter((person) => person !== candidate),
  };
}

/** The board after the API confirmed a placement: the new version, so the next move sends the right If-Match. */
export function withPlacementVersion(board: NineBoxBoard, personId: string, version: number): NineBoxBoard {
  return {
    ...board,
    placed: board.placed.map((placement) => (placement.person.id === personId ? { ...placement, version } : placement)),
  };
}

export interface CellBox {
  cell: Cell;
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** The cell under a point (page coordinates, as the boxes are), or null when it is over none of them. */
export function cellAtPoint(boxes: readonly CellBox[], point: { x: number; y: number }): Cell | null {
  const hit = boxes.find((box) => point.x >= box.left && point.x <= box.right && point.y >= box.top && point.y <= box.bottom);
  return hit?.cell ?? null;
}

/** "Moved Priya Nair to High performer, high potential.": what the live region says after a move. */
export function moveAnnouncement(name: string, to: Cell): string {
  return `Moved ${name} to ${cellName(to)}.`;
}
