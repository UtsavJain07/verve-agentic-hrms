import { describe, expect, it } from "vitest";

import { toNineBoxBoard } from "@/lib/performance/mappers";
import {
  GRID_CELLS,
  cellAtPoint,
  cellName,
  cellOf,
  cellTitle,
  moveAnnouncement,
  moveOnBoard,
  peopleIn,
  unplacedPeople,
  withPlacementVersion,
} from "@/lib/performance/ninebox";

import { candidateSource, placementSource } from "../../support/talent";

const board = toNineBoxBoard({
  placements: [placementSource("Priya Nair", 2, 2, 3), placementSource("Arjun Mehta", 2, 2, 1), placementSource("Rohan Das", 3, 1, 2)],
  unplaced: [candidateSource("Kabir Shah", 3), candidateSource("Meera Iyer")],
});

describe("cells", () => {
  it("reads high potential first, low performance on the left", () => {
    expect(GRID_CELLS.map(cellTitle)).toEqual([
      "Rough diamond",
      "Emerging talent",
      "Star",
      "Inconsistent player",
      "Core player",
      "Key player",
      "Needs support",
      "Solid contributor",
      "Trusted professional",
    ]);
  });

  it("names a cell in words: performance, then potential", () => {
    expect(cellName({ performance: 3, potential: 3 })).toBe("High performer, high potential");
    expect(cellName({ performance: 1, potential: 2 })).toBe("Low performer, moderate potential");
  });

  it("says where someone went", () => {
    expect(moveAnnouncement("Priya Nair", { performance: 3, potential: 3 })).toBe("Moved Priya Nair to High performer, high potential.");
  });
});

describe("who sits where", () => {
  it("lists a cell's people and the unplaced by name", () => {
    expect(peopleIn(board, { performance: 2, potential: 2 }).map((placement) => placement.person.name)).toEqual(["Arjun Mehta", "Priya Nair"]);
    expect(unplacedPeople(board).map((candidate) => candidate.person.name)).toEqual(["Kabir Shah", "Meera Iyer"]);
    expect(cellOf(board, "emp-rohan-das")).toEqual({ performance: 3, potential: 1 });
    expect(cellOf(board, "emp-kabir-shah")).toBeNull();
  });
});

describe("moving", () => {
  it("moves a placed person and keeps their version for If-Match", () => {
    const moved = moveOnBoard(board, "emp-priya-nair", { performance: 3, potential: 3 });
    expect(moved.placed.find((placement) => placement.person.id === "emp-priya-nair")).toMatchObject({ performance: 3, potential: 3, version: 3 });
    expect(board.placed.find((placement) => placement.person.id === "emp-priya-nair")).toMatchObject({ performance: 2, potential: 2 });
  });

  it("places someone from the tray with no version yet", () => {
    const moved = moveOnBoard(board, "emp-kabir-shah", { performance: 3, potential: 2 });
    expect(moved.unplaced.map((candidate) => candidate.person.name)).toEqual(["Meera Iyer"]);
    expect(moved.placed.at(-1)).toMatchObject({ person: { name: "Kabir Shah" }, performance: 3, potential: 2, version: null });
  });

  it("changes nothing for a move to the same cell or for someone not on the board", () => {
    expect(moveOnBoard(board, "emp-priya-nair", { performance: 2, potential: 2 })).toBe(board);
    expect(moveOnBoard(board, "emp-nobody", { performance: 1, potential: 1 })).toBe(board);
  });

  it("records the version the API answered with", () => {
    const placed = withPlacementVersion(moveOnBoard(board, "emp-kabir-shah", { performance: 3, potential: 2 }), "emp-kabir-shah", 1);
    expect(placed.placed.find((placement) => placement.person.id === "emp-kabir-shah")?.version).toBe(1);
  });
});

describe("dropping", () => {
  const boxes = [
    { cell: { performance: 1, potential: 3 } as const, left: 0, top: 0, right: 100, bottom: 100 },
    { cell: { performance: 2, potential: 3 } as const, left: 110, top: 0, right: 210, bottom: 100 },
  ];

  it("finds the cell under the pointer", () => {
    expect(cellAtPoint(boxes, { x: 150, y: 50 })).toEqual({ performance: 2, potential: 3 });
    expect(cellAtPoint(boxes, { x: 100, y: 100 })).toEqual({ performance: 1, potential: 3 });
  });

  it("finds none in the gaps or outside", () => {
    expect(cellAtPoint(boxes, { x: 105, y: 50 })).toBeNull();
    expect(cellAtPoint(boxes, { x: 50, y: 300 })).toBeNull();
  });
});
