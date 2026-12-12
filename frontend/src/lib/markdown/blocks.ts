/*
 * The block level of Verve's Markdown subset: paragraphs, third- and
 * fourth-level headings ("### " and "#### "), bullet and numbered lists, and
 * quotes ("> "). Everything else (other heading levels, code fences, tables,
 * rules, HTML) is paragraph text, shown exactly as written. Parsing goes line
 * by line and never backtracks; lists and quotes nest at most MAX_NESTING
 * deep, so even hostile input stays fast and shallow.
 */

export type Block =
  | { kind: "paragraph"; text: string }
  | { kind: "heading"; level: 3 | 4; text: string }
  | { kind: "list"; ordered: boolean; start: number; tight: boolean; items: Block[][] }
  | { kind: "quote"; children: Block[] };

/** Lists and quotes nest at most this deep; markers deeper than that are text. */
export const MAX_NESTING = 4;

const TAB_STOP = 4;
/** "1234567890." is text: list numbers have at most nine digits. */
const MAX_ORDINAL_DIGITS = 9;

interface ListMarker {
  ordered: boolean;
  /** "-", "+" or "*" for bullets; "." or ")" after the number of a numbered item. */
  delimiter: string;
  start: number;
  /** Columns from the start of the line to the item's text; continuation lines are indented at least this far. */
  contentOffset: number;
  /** The item's text on the marker's line. */
  content: string;
}

/** The line with tabs turned into spaces (stops every four columns), so indentation can be counted. */
function expandTabs(line: string): string {
  if (!line.includes("\t")) {
    return line;
  }
  let expanded = "";
  for (const char of line) {
    expanded += char === "\t" ? " ".repeat(TAB_STOP - (expanded.length % TAB_STOP)) : char;
  }
  return expanded;
}

function leadingSpaces(line: string): number {
  let count = 0;
  while (line[count] === " ") {
    count += 1;
  }
  return count;
}

function isBlank(line: string): boolean {
  return line.trim() === "";
}

function isDigit(char: string | undefined): boolean {
  return char !== undefined && char >= "0" && char <= "9";
}

/** "---", "* * *", "___": a rule in full Markdown. Here it is text, but it must not be read as a list item. */
function isThematicBreak(line: string): boolean {
  if (leadingSpaces(line) > 3) {
    return false;
  }
  const marks = line.replace(/[ \t]/g, "");
  return marks.length >= 3 && /^(?:-+|\*+|_+)$/.test(marks);
}

/** "### Title ###" → "Title": an optional closing run of #s, when a space comes before it. */
function withoutClosingHashes(text: string): string {
  let end = text.length;
  while (end > 0 && text[end - 1] === "#") {
    end -= 1;
  }
  if (end === text.length) {
    return text;
  }
  if (end === 0) {
    return "";
  }
  return text[end - 1] === " " ? text.slice(0, end).trimEnd() : text;
}

function headingOf(line: string): Block | null {
  const indent = leadingSpaces(line);
  if (indent > 3) {
    return null;
  }
  let level = 0;
  while (line[indent + level] === "#") {
    level += 1;
  }
  if (level !== 3 && level !== 4) {
    return null;
  }
  const after = line[indent + level];
  if (after !== undefined && after !== " ") {
    return null;
  }
  const text = withoutClosingHashes(line.slice(indent + level).trim());
  // An empty heading would be an empty landmark for screen readers; it stays text.
  return text === "" ? null : { kind: "heading", level, text };
}

/** The text after "> ", or null when the line is not part of a quote. */
function quoteContentOf(line: string): string | null {
  const indent = leadingSpaces(line);
  if (indent > 3 || line[indent] !== ">") {
    return null;
  }
  const start = line[indent + 1] === " " ? indent + 2 : indent + 1;
  return line.slice(start);
}

function listMarkerOf(line: string): ListMarker | null {
  const indent = leadingSpaces(line);
  if (indent > 3 || isThematicBreak(line)) {
    return null;
  }
  let position = indent;
  let ordered = false;
  let delimiter: string;
  let start = 1;
  const first = line[position];
  if (first === "-" || first === "+" || first === "*") {
    delimiter = first;
    position += 1;
  } else {
    let digits = 0;
    while (digits <= MAX_ORDINAL_DIGITS && isDigit(line[position + digits])) {
      digits += 1;
    }
    const after = line[position + digits];
    if (digits === 0 || digits > MAX_ORDINAL_DIGITS || (after !== "." && after !== ")")) {
      return null;
    }
    ordered = true;
    delimiter = after;
    start = Number(line.slice(position, position + digits));
    position += digits + 1;
  }
  const rest = line.slice(position);
  if (isBlank(rest)) {
    return { ordered, delimiter, start, contentOffset: position + 1, content: "" };
  }
  const gap = leadingSpaces(rest);
  if (gap === 0) {
    // "-item" and "1.5" are text, not list items.
    return null;
  }
  // Five or more spaces would start indented code in full Markdown; here the text starts one space in.
  const width = gap > 4 ? 1 : gap;
  return { ordered, delimiter, start, contentOffset: position + width, content: rest.slice(width) };
}

/** A numbered list may only interrupt a paragraph when it starts at 1, so "in 2024. We…" stays a sentence. */
function canInterruptParagraph(marker: ListMarker): boolean {
  return marker.content !== "" && (!marker.ordered || marker.start === 1);
}

function sameList(a: ListMarker, b: ListMarker): boolean {
  return a.ordered === b.ordered && a.delimiter === b.delimiter;
}

/** Whether `line` starts a new block here, rather than continuing a paragraph. */
function startsBlock(line: string, depth: number): boolean {
  if (headingOf(line) !== null) {
    return true;
  }
  return depth < MAX_NESTING && (quoteContentOf(line) !== null || listMarkerOf(line) !== null);
}

function readQuote(lines: readonly string[], first: number, depth: number): { block: Block; next: number } {
  const inner: string[] = [];
  let index = first;
  while (index < lines.length) {
    const line = lines[index]!;
    const content = quoteContentOf(line);
    if (content !== null) {
      inner.push(content);
      index += 1;
      continue;
    }
    // "Lazy" continuation: a plain line straight after quoted text carries on the quote's paragraph.
    const previous = inner[inner.length - 1];
    if (previous !== undefined && !isBlank(previous) && !isBlank(line) && !startsBlock(line, depth)) {
      inner.push(line.trim());
      index += 1;
      continue;
    }
    break;
  }
  return { block: { kind: "quote", children: parseLines(inner, depth + 1) }, next: index };
}

function readList(lines: readonly string[], first: number, marker: ListMarker, depth: number): { block: Block; next: number } {
  const items: Block[][] = [];
  let tight = true;
  let current: ListMarker = marker;
  let index = first;
  for (;;) {
    const itemLines = [current.content];
    index += 1;
    while (index < lines.length) {
      const line = lines[index]!;
      if (isBlank(line)) {
        itemLines.push("");
      } else if (leadingSpaces(line) >= current.contentOffset) {
        itemLines.push(line.slice(current.contentOffset));
      } else if (!isBlank(itemLines[itemLines.length - 1]!) && !startsBlock(line, depth)) {
        // Lazy continuation of the item's text.
        itemLines.push(line.trim());
      } else {
        break;
      }
      index += 1;
    }
    let endedWithBlank = false;
    while (itemLines.length > 1 && isBlank(itemLines[itemLines.length - 1]!)) {
      itemLines.pop();
      endedWithBlank = true;
    }
    if (itemLines.some(isBlank)) {
      tight = false;
    }
    items.push(parseLines(itemLines, depth + 1));

    const next = index < lines.length ? listMarkerOf(lines[index]!) : null;
    if (next === null || !sameList(next, marker)) {
      break;
    }
    if (endedWithBlank) {
      tight = false;
    }
    current = next;
  }
  return { block: { kind: "list", ordered: marker.ordered, start: marker.start, tight, items }, next: index };
}

function parseLines(lines: readonly string[], depth: number): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const endParagraph = () => {
    if (paragraph.length > 0) {
      blocks.push({ kind: "paragraph", text: paragraph.join("\n") });
      paragraph = [];
    }
  };

  let index = 0;
  while (index < lines.length) {
    const line = lines[index]!;
    if (isBlank(line)) {
      endParagraph();
      index += 1;
      continue;
    }
    const heading = headingOf(line);
    if (heading !== null) {
      endParagraph();
      blocks.push(heading);
      index += 1;
      continue;
    }
    if (depth < MAX_NESTING) {
      if (quoteContentOf(line) !== null) {
        endParagraph();
        const quote = readQuote(lines, index, depth);
        blocks.push(quote.block);
        index = quote.next;
        continue;
      }
      const marker = listMarkerOf(line);
      if (marker !== null && (paragraph.length === 0 || canInterruptParagraph(marker))) {
        endParagraph();
        const list = readList(lines, index, marker, depth);
        blocks.push(list.block);
        index = list.next;
        continue;
      }
    }
    paragraph.push(line.trim());
    index += 1;
  }
  endParagraph();
  return blocks;
}

/** The blocks of a Markdown text, outermost first. */
export function parseBlocks(source: string): Block[] {
  // One kind of line ending, no NUL characters (CommonMark replaces them for safety), and no tabs:
  // every line below is tab-free, so indentation is a simple count of spaces.
  const normalised = source.replace(/\r\n?/g, "\n").replace(/\u0000/g, "�");
  return parseLines(normalised.split("\n").map(expandTabs), 0);
}
