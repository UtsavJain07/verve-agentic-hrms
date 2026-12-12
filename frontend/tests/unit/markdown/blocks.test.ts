import { describe, expect, it } from "vitest";

import { MAX_NESTING, parseBlocks, type Block } from "@/lib/markdown/blocks";
import { excerptOf, plainTextOf } from "@/lib/markdown/plain-text";

const paragraph = (text: string): Block => ({ kind: "paragraph", text });

/** How deep quotes go in `blocks`, following the first quote at each level. */
function quoteDepth(blocks: Block[]): number {
  const quote = blocks.find((block) => block.kind === "quote");
  return quote?.kind === "quote" ? 1 + quoteDepth(quote.children) : 0;
}

describe("parseBlocks", () => {
  it("splits paragraphs on blank lines and joins the lines of one paragraph", () => {
    expect(parseBlocks("First line\nsecond line\n\n\nNext paragraph")).toEqual([paragraph("First line\nsecond line"), paragraph("Next paragraph")]);
    expect(parseBlocks("Windows\r\nline endings\r\n\r\nwork")).toEqual([paragraph("Windows\nline endings"), paragraph("work")]);
  });

  it("reads third- and fourth-level headings, and shows every other level as text", () => {
    expect(parseBlocks("### What changes\n#### From January ####")).toEqual([
      { kind: "heading", level: 3, text: "What changes" },
      { kind: "heading", level: 4, text: "From January" },
    ]);
    expect(parseBlocks("# Big\n## Bigger\n##### Small\n###No space\n###")).toEqual([paragraph("# Big\n## Bigger\n##### Small\n###No space\n###")]);
  });

  it("reads bullet and numbered lists, with their start number and nesting", () => {
    expect(parseBlocks("- Pune\n- Bengaluru\n  - HQ")).toEqual([
      {
        kind: "list",
        ordered: false,
        start: 1,
        tight: true,
        items: [[paragraph("Pune")], [paragraph("Bengaluru"), { kind: "list", ordered: false, start: 1, tight: true, items: [[paragraph("HQ")]] }]],
      },
    ]);
    expect(parseBlocks("3. Third\n4. Fourth")).toEqual([{ kind: "list", ordered: true, start: 3, tight: true, items: [[paragraph("Third")], [paragraph("Fourth")]] }]);
  });

  it("marks a list loose when blank lines separate its items", () => {
    const [list] = parseBlocks("- one\n\n- two");
    expect(list).toMatchObject({ kind: "list", tight: false });
  });

  it("does not start a list mid-sentence, or for rules and numbers without a space", () => {
    expect(parseBlocks("Founded in\n2019. Still here")).toEqual([paragraph("Founded in\n2019. Still here")]);
    expect(parseBlocks("---\n* * *\n-not a list\n1.5 times")).toEqual([paragraph("---\n* * *\n-not a list\n1.5 times")]);
  });

  it("reads quotes, with a plain line straight after carrying on the quote", () => {
    expect(parseBlocks("> Quoted\ncarried on\n\nAfter")).toEqual([{ kind: "quote", children: [paragraph("Quoted\ncarried on")] }, paragraph("After")]);
  });

  it("shows code fences, tables and HTML as paragraph text", () => {
    const source = "```js\nalert(1)\n```\n| a | b |\n<div>hi</div>";
    expect(parseBlocks(source)).toEqual([paragraph(source)]);
  });

  it("stops nesting at the limit and keeps the deeper markers as text", () => {
    const blocks = parseBlocks(`${"> ".repeat(50)}deep`);
    expect(quoteDepth(blocks)).toBe(MAX_NESTING);
    expect(plainTextOf(`${"> ".repeat(50)}deep`)).toBe(`${"> ".repeat(50 - MAX_NESTING)}deep`);
  });

  it("parses a 20,000-character post of mixed blocks quickly", () => {
    const source = "### Heading\n- item *one*\n  - nested **two**\n> quote `code`\n\n".repeat(400).slice(0, 20_000);
    const started = performance.now();
    const blocks = parseBlocks(source);
    expect(performance.now() - started).toBeLessThan(1_000);
    expect(blocks.length).toBeGreaterThan(300);
  });

  it("parses thousands of one-line lists of alternating kinds quickly", () => {
    const source = "- a\n1. b\n".repeat(5_000);
    const started = performance.now();
    expect(parseBlocks(source)).toHaveLength(10_000);
    expect(performance.now() - started).toBeLessThan(1_000);
  });
});

describe("plain text", () => {
  it("drops the markup and keeps the words on one line", () => {
    expect(plainTextOf("### Office move\nWe move on **Monday**.\n\n- Pack your *desk*\n- See [the plan](https://example.com)")).toBe(
      "Office move We move on Monday. Pack your desk See the plan",
    );
  });

  it("cuts long text at a word with an ellipsis", () => {
    expect(excerptOf("Short and sweet.", 40)).toBe("Short and sweet.");
    expect(excerptOf("The quarterly town hall moves to the large meeting room on the third floor.", 40)).toBe("The quarterly town hall moves to the…");
  });
});
