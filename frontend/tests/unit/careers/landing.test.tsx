import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Bento } from "@/components/marketing/bento";
import { SiteHeader } from "@/components/marketing/site-header";
import { ThemeProvider } from "@/components/theme/theme-provider";

vi.mock("next/navigation", () => ({ usePathname: () => "/careers" }));

interface Span {
  columns: number;
  rows: number;
}

/** The cells a tile takes at `width` columns, read from its grid classes as the browser would. */
function spanAt(tile: Element, width: 2 | 4): Span {
  const classes = tile.className.split(/\s+/);
  return {
    columns: classes.includes("sm:col-span-2") ? 2 : 1,
    rows: width === 4 && classes.includes("lg:row-span-2") ? 2 : 1,
  };
}

/** CSS grid's row-by-row auto-placement: which cells end up filled, row by row. */
function place(spans: readonly Span[], width: number): boolean[][] {
  const rows: boolean[][] = [];
  const taken = (row: number, column: number) => rows[row]?.[column] === true;
  const fits = (row: number, column: number, span: Span) => {
    for (let r = row; r < row + span.rows; r += 1) {
      for (let c = column; c < column + span.columns; c += 1) {
        if (taken(r, c)) return false;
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
      rows[r] ??= Array.from({ length: width }, () => false);
      for (let c = column; c < column + span.columns; c += 1) {
        rows[r]![c] = true;
      }
    }
    cursor = { row, column: column + span.columns };
  }
  return rows;
}

function bentoTiles(): Element[] {
  render(<Bento />);
  const grid = screen.getByRole("region", { name: "One piece at a time" }).querySelector("ul");
  return Array.from(grid?.children ?? []);
}

function titleOf(tile: Element): string {
  return within(tile as HTMLElement).getAllByRole("heading", { level: 3 })[0]?.textContent ?? "";
}

describe("the landing page's bento", () => {
  it("lights Recruiting, Onboarding, Policy answers and Vera, each leading to its pages", () => {
    const tiles = bentoTiles() as HTMLElement[];
    const lit = tiles.filter((tile) => within(tile).queryByText("Live"));
    expect(lit.map(titleOf).slice(-4)).toEqual(["Recruiting", "Onboarding", "Policy answers", "Vera, the AI copilot"]);

    const [recruiting, onboarding, policies, vera] = lit.slice(-4);
    expect(within(recruiting!).getByRole("link", { name: "See the open jobs" }).getAttribute("href")).toBe("/careers");
    expect(within(onboarding!).getByRole("link", { name: "Follow a checklist" }).getAttribute("href")).toBe("/app/onboarding");
    expect(within(policies!).getByRole("link", { name: "Read the policies" }).getAttribute("href")).toBe("/app/knowledge");
    expect(within(vera!).getByRole("link", { name: "Ask Vera" }).getAttribute("href")).toBe("/app/vera");
  });

  it("keeps the MCP server and VerveBench outlined, with nothing to open yet", () => {
    const tiles = bentoTiles() as HTMLElement[];
    const coming = tiles.filter((tile) => within(tile).queryByText("Coming"));
    expect(coming.map(titleOf)).toEqual(["MCP server", "VerveBench evaluations"]);
    for (const tile of coming) {
      expect(within(tile).queryByRole("link")).toBeNull();
    }
    expect(tiles.filter((tile) => within(tile).queryByText("Recruiting"))).toHaveLength(1);
  });

  it.each([
    [2, 28],
    [4, 32],
  ] as const)("leaves no empty cell at %i columns", (width, cells) => {
    const rows = place(bentoTiles().map((tile) => spanAt(tile, width)), width);

    expect(rows.flat().filter(Boolean)).toHaveLength(cells);
    expect(rows.every((row) => row.every(Boolean))).toBe(true);
  });
});

describe("the marketing header", () => {
  it("links to the open jobs, marked as the page while on it, before system status", () => {
    render(
      <ThemeProvider>
        <SiteHeader />
      </ThemeProvider>,
    );

    const links = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(["Careers", "System status"]);
    expect(links[0]?.getAttribute("href")).toBe("/careers");
    expect(links[0]?.getAttribute("aria-current")).toBe("page");
    expect(links[1]?.hasAttribute("aria-current")).toBe(false);
  });
});
