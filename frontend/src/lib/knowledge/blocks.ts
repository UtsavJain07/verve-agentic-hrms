import type { ContentBlockView, TextRange, VersionContentView } from "./types";

/*
 * A version's text as the viewer lays it out: headings, paragraphs, lists
 * and tables, straight from the blocks' offsets. Every character the page
 * shows keeps its place in the text, so a passage's span or a cited
 * sentence's span (both offsets into the same text) can be marked exactly
 * where it is. The text is never sent through a Markdown renderer, which
 * would move characters around.
 *
 * Only the joints between blocks are left out: the blank lines between
 * them, a heading's "#" marks, a list item's bullet, a table's pipes, line
 * ends and the line of dashes under a Markdown table's header.
 */

export type HeadingTag = "h2" | "h3" | "h4" | "h5" | "h6";

export interface HeadingModel {
  kind: "heading";
  key: string;
  tag: HeadingTag;
  run: TextRange;
}

export interface ParagraphModel {
  kind: "paragraph";
  key: string;
  run: TextRange;
}

export interface ListItemModel {
  key: string;
  run: TextRange;
  /** A number the item was written with ("3.", "2)"); a bullet is drawn instead when there is none. */
  number: string | null;
  depth: number;
}

/** List items next to each other, as one list. */
export interface ListModel {
  kind: "list";
  key: string;
  items: ListItemModel[];
}

export interface TableModel {
  kind: "table";
  key: string;
  /** The whole table block, rows and joints included. */
  span: TextRange;
  /** The first row, which names the columns. */
  head: TextRange[];
  body: TextRange[][];
  columns: number;
}

export type BlockModel = HeadingModel | ParagraphModel | ListModel | TableModel;

const SPACE = /\s/;

/** The range without the white space at either end. */
function trimmed(text: string, start: number, end: number): TextRange {
  let from = start;
  let to = end;
  while (from < to && SPACE.test(text.charAt(from))) {
    from += 1;
  }
  while (to > from && SPACE.test(text.charAt(to - 1))) {
    to -= 1;
  }
  return { start: from, end: to };
}

/** Blocks that point inside the text, in reading order; anything else is left out rather than guessed at. */
function usableBlocks(content: VersionContentView): ContentBlockView[] {
  return content.blocks
    .filter((block) => Number.isInteger(block.start) && Number.isInteger(block.end) && block.start >= 0 && block.start < block.end && block.end <= content.text.length)
    .sort((a, b) => a.start - b.start);
}

/**
 * Heading levels as page headings under the page's own h1: the shallowest
 * level becomes h2, and no heading is more than one level deeper than the
 * one before it, so the outline has no gaps.
 */
export function headingTags(levels: readonly number[]): HeadingTag[] {
  const shallowest = levels.length > 0 ? Math.min(...levels) : 1;
  let previous = 1;
  return levels.map((level) => {
    const depth = Math.max(2, Math.min(2 + (level - shallowest), previous + 1, 6));
    previous = depth;
    return `h${depth}` as HeadingTag;
  });
}

/** The "## " a Markdown heading starts with. */
const HEADING_MARKER = /^#{1,6}[ \t]+/;

/** A heading's words, without the marks a Markdown heading is written with. */
function headingRun(text: string, block: ContentBlockView): TextRange {
  const run = trimmed(text, block.start, block.end);
  const marker = HEADING_MARKER.exec(text.slice(run.start, run.end));
  return marker ? { start: run.start + marker[0].length, end: run.end } : run;
}

/** "- ", "• ", "3. " or "2) " at the start of a list item. */
const MARKER = /^(?:([-*+•–])|(\d{1,3}[.)]))[ \t]+/;

/** How deep a list item is nested, from its indentation: two spaces or a tab a level. */
function depthOf(text: string, block: ContentBlockView): number {
  const indent = /^[ \t]*/.exec(text.slice(block.start, Math.min(block.end, block.start + 16)))?.[0] ?? "";
  return Math.floor(indent.replace(/\t/g, "  ").length / 2);
}

function listItem(text: string, block: ContentBlockView): ListItemModel {
  const run = trimmed(text, block.start, block.end);
  const marker = MARKER.exec(text.slice(run.start, run.end));
  return {
    key: String(block.start),
    run: marker ? { start: run.start + marker[0].length, end: run.end } : run,
    number: marker?.[2] ?? null,
    depth: depthOf(text, block),
  };
}

/** Whether the character at `index` is a column's border: a pipe that is not escaped. */
function isPipe(text: string, index: number): boolean {
  return text.charAt(index) === "|" && text.charAt(index - 1) !== "\\";
}

/** The cells of one table row, from "| a | b |" or "a | b". */
export function cellsOf(text: string, start: number, end: number): TextRange[] {
  const line = trimmed(text, start, end);
  if (line.start === line.end) {
    return [];
  }
  const from = isPipe(text, line.start) ? line.start + 1 : line.start;
  const to = line.end > from && isPipe(text, line.end - 1) ? line.end - 1 : line.end;
  const cells: TextRange[] = [];
  let cellStart = from;
  for (let index = from; index <= to; index += 1) {
    if (index === to || isPipe(text, index)) {
      cells.push(trimmed(text, cellStart, index));
      cellStart = index + 1;
    }
  }
  return cells;
}

/** The "---|:---:" line under a Markdown table's header. */
function isRule(text: string, cells: readonly TextRange[]): boolean {
  return cells.length > 0 && cells.every((cell) => /^:?-+:?$/.test(text.slice(cell.start, cell.end)));
}

/** A table block's rows, one per line, each split into cells. */
export function tableRows(text: string, block: TextRange): TextRange[][] {
  const rows: TextRange[][] = [];
  let lineStart = block.start;
  while (lineStart < block.end) {
    const newline = text.indexOf("\n", lineStart);
    const lineEnd = newline === -1 || newline > block.end ? block.end : newline;
    const cells = cellsOf(text, lineStart, lineEnd);
    if (cells.length > 0 && !isRule(text, cells)) {
      rows.push(cells);
    }
    lineStart = lineEnd + 1;
  }
  return rows;
}

function table(text: string, block: ContentBlockView): TableModel | ParagraphModel {
  const [head, ...body] = tableRows(text, block);
  if (head === undefined) {
    return { kind: "paragraph", key: String(block.start), run: trimmed(text, block.start, block.end) };
  }
  const span = { start: block.start, end: block.end };
  return { kind: "table", key: String(block.start), span, head, body, columns: Math.max(head.length, ...body.map((row) => row.length)) };
}

/** The version's text as headings, paragraphs, lists and tables, in reading order. */
export function documentModel(content: VersionContentView): BlockModel[] {
  const { text } = content;
  const blocks = usableBlocks(content);
  const tags = headingTags(blocks.filter((block) => block.kind === "heading").map((block) => block.level));
  let heading = 0;
  const model: BlockModel[] = [];
  for (const block of blocks) {
    if (block.kind === "heading") {
      model.push({ kind: "heading", key: String(block.start), tag: tags[heading] ?? "h2", run: headingRun(text, block) });
      heading += 1;
    } else if (block.kind === "list_item") {
      const previous = model.at(-1);
      if (previous?.kind === "list") {
        previous.items.push(listItem(text, block));
      } else {
        model.push({ kind: "list", key: String(block.start), items: [listItem(text, block)] });
      }
    } else if (block.kind === "table") {
      model.push(table(text, block));
    } else {
      model.push({ kind: "paragraph", key: String(block.start), run: trimmed(text, block.start, block.end) });
    }
  }
  return model;
}

/** The tables' whole spans, in reading order. */
export function tableSpans(model: readonly BlockModel[]): TextRange[] {
  return model.flatMap((block) => (block.kind === "table" ? [block.span] : []));
}

/** Every stretch of text the page shows, in order: what passages and highlights can land on. */
export function visibleRuns(model: readonly BlockModel[]): TextRange[] {
  return model.flatMap((block): TextRange[] => {
    switch (block.kind) {
      case "heading":
      case "paragraph":
        return [block.run];
      case "list":
        return block.items.map((item) => item.run);
      case "table":
        return [...block.head, ...block.body.flat()];
    }
  });
}
