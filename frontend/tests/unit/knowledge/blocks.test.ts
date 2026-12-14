import { describe, expect, it } from "vitest";

import { cellsOf, documentModel, headingTags, tableRows, tableSpans, visibleRuns, type BlockModel } from "@/lib/knowledge/blocks";
import { toContentView } from "@/lib/knowledge/mappers";
import type { TextRange, VersionContentView } from "@/lib/knowledge/types";

import { contentSource, DESK_POLICY, DESK_TABLE } from "../../support/knowledge";

function textOf(text: string, range: TextRange | undefined): string {
  return range === undefined ? "" : text.slice(range.start, range.end);
}

describe("heading levels", () => {
  it("start at h2 under the page's own heading, whatever level the file starts at", () => {
    expect(headingTags([1, 2, 2, 3])).toEqual(["h2", "h3", "h3", "h4"]);
    expect(headingTags([2, 3])).toEqual(["h2", "h3"]);
  });

  it("never skip a level, and stop at h6", () => {
    expect(headingTags([1, 4, 2])).toEqual(["h2", "h3", "h3"]);
    expect(headingTags([1, 2, 3, 4, 5, 6, 7])).toEqual(["h2", "h3", "h4", "h5", "h6", "h6", "h6"]);
    expect(headingTags([])).toEqual([]);
  });
});

describe("table rows", () => {
  it("split a row at its pipes, without the framing ones", () => {
    const text = "| Zone | Floor |";
    expect(cellsOf(text, 0, text.length).map((cell) => textOf(text, cell))).toEqual(["Zone", "Floor"]);
    const bare = "Quiet | 3";
    expect(cellsOf(bare, 0, bare.length).map((cell) => textOf(bare, cell))).toEqual(["Quiet", "3"]);
  });

  it("keep an escaped pipe inside its cell", () => {
    const text = "| a \\| b | c |";
    expect(cellsOf(text, 0, text.length).map((cell) => textOf(text, cell))).toEqual(["a \\| b", "c"]);
  });

  it("leave out the line of dashes under the header", () => {
    const rows = tableRows(DESK_TABLE, { start: 0, end: DESK_TABLE.length });
    expect(rows.map((row) => row.map((cell) => textOf(DESK_TABLE, cell)))).toEqual([
      ["Zone", "Floor", "Desks"],
      ["Quiet", "3", "40"],
      ["Team", "4", "120"],
      ["Visitors", "1", "12"],
    ]);
  });
});

describe("the document model", () => {
  const content = toContentView(contentSource(DESK_POLICY));
  const model = documentModel(content);

  function kinds(blocks: BlockModel[]): string[] {
    return blocks.map((block) => (block.kind === "heading" ? block.tag : block.kind));
  }

  it("lays the blocks out in reading order, list items together as one list", () => {
    expect(kinds(model)).toEqual(["h2", "paragraph", "h3", "list", "h3", "table", "paragraph"]);
  });

  it("drops a Markdown heading's marks and a list item's bullet, keeping every offset", () => {
    const [title, , section, list] = model;
    expect(title?.kind === "heading" && textOf(content.text, title.run)).toBe("Desk booking policy");
    expect(section?.kind === "heading" && textOf(content.text, section.run)).toBe("Booking a desk");
    expect(list?.kind === "list" && list.items.map((item) => textOf(content.text, item.run))).toEqual([
      "Book a desk up to 14 days ahead.",
      "Cancel a booking you no longer need by 10:00 on the day.",
    ]);
  });

  it("keeps a list item's number, and its depth from its indentation", () => {
    const numbered = documentModel(
      toContentView(
        contentSource([
          { kind: "list_item", text: "1. Ask your manager." },
          { kind: "list_item", text: "  2) Then book it." },
        ]),
      ),
    );
    const [list] = numbered;
    expect(list?.kind === "list" && list.items.map((item) => [item.number, item.depth])).toEqual([
      ["1.", 0],
      ["2)", 1],
    ]);
  });

  it("makes a table of a table block, its header row apart", () => {
    const table = model.find((block) => block.kind === "table");
    expect(table?.kind).toBe("table");
    if (table?.kind !== "table") {
      return;
    }
    expect(table.columns).toBe(3);
    expect(table.head.map((cell) => textOf(content.text, cell))).toEqual(["Zone", "Floor", "Desks"]);
    expect(table.body).toHaveLength(3);
    expect(textOf(content.text, table.span)).toBe(DESK_TABLE);
    expect(tableSpans(model)).toEqual([table.span]);
  });

  it("shows a table block with no rows as a paragraph", () => {
    const [block] = documentModel(toContentView(contentSource([{ kind: "table", text: "| --- |" }])));
    expect(block?.kind).toBe("paragraph");
  });

  it("leaves out blocks that point outside the text", () => {
    const broken: VersionContentView = {
      text: "One line.",
      blocks: [
        { kind: "paragraph", level: 0, start: 0, end: 9, page: null },
        { kind: "paragraph", level: 0, start: 4, end: 40, page: null },
        { kind: "paragraph", level: 0, start: 5, end: 5, page: null },
        { kind: "paragraph", level: 0, start: -1, end: 3, page: null },
      ],
    };
    expect(documentModel(broken)).toHaveLength(1);
  });

  it("lists every stretch of text the page shows, in reading order", () => {
    const runs = visibleRuns(model);
    expect(runs.map((run) => textOf(content.text, run)).slice(0, 4)).toEqual([
      "Desk booking policy",
      "This policy explains how to book a desk at any office. It applies to everyone who works from an office.",
      "Booking a desk",
      "Book a desk up to 14 days ahead.",
    ]);
    for (let index = 1; index < runs.length; index += 1) {
      expect(runs[index]?.start).toBeGreaterThanOrEqual(runs[index - 1]?.end ?? 0);
    }
  });

  it("renders a 60-page policy whole", () => {
    const paragraph = "Each paragraph of this long policy says the same thing in many words, so the page has plenty to lay out. ";
    const specs = Array.from({ length: 2400 }, (_, index) =>
      index % 40 === 0 ? { kind: "heading" as const, level: 2, text: `Section ${index / 40 + 1}` } : { kind: "paragraph" as const, text: paragraph },
    );
    const long = toContentView(contentSource(specs));
    expect(long.text.length).toBeLessThanOrEqual(300_000);
    const runs = visibleRuns(documentModel(long));
    expect(runs).toHaveLength(2400);
    expect(runs.at(-1)?.end).toBe(long.text.trimEnd().length);
  });
});
