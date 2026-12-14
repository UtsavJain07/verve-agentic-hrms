import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Bento } from "@/components/marketing/bento";

interface Span {
  columns: number;
  rows: number;
}

/** The cells a tile takes at `width` columns, read from its grid classes as the browser would. */
function spanAt(tile: Element, width: 2 | 4): Span {
  const classes = tile.className.split(/\s+/);
  return { columns: classes.includes("sm:col-span-2") ? 2 : 1, rows: width === 4 && classes.includes("lg:row-span-2") ? 2 : 1 };
}

/** CSS grid's row-by-row auto-placement (dense off): the cells each row ends up with. */
function place(spans: readonly Span[], width: number): boolean[][] {
  const rows: boolean[][] = [];
  const fits = (row: number, column: number, span: Span) => {
    for (let r = row; r < row + span.rows; r += 1) {
      for (let c = column; c < column + span.columns; c += 1) {
        if (rows[r]?.[c] === true) {
          return false;
        }
      }
    }
    return true;
  };
  let cursor = { row: 0, column: 0 };
  for (const span of spans) {
    let { row, column } = cursor;
    while (column + span.columns > width || !fits(row, column, span)) {
      if (column + span.columns > width) {
        row += 1;
        column = 0;
      } else {
        column += 1;
      }
    }
    for (let r = row; r < row + span.rows; r += 1) {
      const cells = rows[r] ?? Array.from({ length: width }, () => false);
      for (let c = column; c < column + span.columns; c += 1) {
        cells[c] = true;
      }
      rows[r] = cells;
    }
    cursor = { row, column: column + span.columns };
  }
  return rows;
}

function tiles(): HTMLElement[] {
  render(<Bento />);
  const grid = screen.getByRole("region", { name: "One piece at a time" }).querySelector("ul");
  return Array.from(grid?.children ?? []) as HTMLElement[];
}

function titleOf(tile: HTMLElement): string {
  return within(tile).getAllByRole("heading", { level: 3 })[0]?.textContent ?? "";
}

describe("the bento's Policy answers tile", () => {
  it("is lit, two by two beside Vera, and leads to the policies", () => {
    const all = tiles();
    const policy = all.find((tile) => titleOf(tile) === "Policy answers");
    expect(policy).toBeDefined();
    if (policy === undefined) {
      return;
    }
    expect(within(policy).getByText("Live")).toBeTruthy();
    expect(within(policy).getByRole("link", { name: "Read the policies" }).getAttribute("href")).toBe("/app/knowledge");
    expect(spanAt(policy, 4)).toEqual({ columns: 2, rows: 2 });
    expect(titleOf(all[all.indexOf(policy) + 1] ?? policy)).toBe("Vera, the AI copilot");
  });

  it("leaves the MCP server, VerveBench and Vera outlined", () => {
    const coming = tiles().filter((tile) => within(tile).queryByText("Coming"));
    expect(coming.map(titleOf)).toEqual(["Vera, the AI copilot", "MCP server", "VerveBench evaluations"]);
  });

  it.each([
    [2, 28],
    [4, 32],
  ] as const)("leaves no empty cell at %i columns", (width, cells) => {
    const rows = place(
      tiles().map((tile) => spanAt(tile, width)),
      width,
    );
    expect(rows.flat().filter(Boolean)).toHaveLength(cells);
    expect(rows.every((row) => row.every(Boolean))).toBe(true);
  });
});
