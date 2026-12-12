import { parseBlocks, type Block } from "./blocks";
import { inlineText, parseInline } from "./inline";

/*
 * A Markdown text as plain words, for places that show a short preview of a
 * post (a list of drafts, the Command Center tile) rather than the post.
 */

function blockText(block: Block): string {
  switch (block.kind) {
    case "paragraph":
    case "heading":
      return inlineText(parseInline(block.text));
    case "list":
      return block.items.map((item) => item.map(blockText).join(" ")).join(" ");
    case "quote":
      return block.children.map(blockText).join(" ");
  }
}

/** The words of a Markdown text without any markup, on one line. */
export function plainTextOf(source: string): string {
  return parseBlocks(source).map(blockText).join(" ").replace(/\s+/g, " ").trim();
}

/** The start of a Markdown text as plain words: at most `maxLength` characters, cut at a word, with an ellipsis. */
export function excerptOf(source: string, maxLength = 160): string {
  const text = plainTextOf(source);
  if (text.length <= maxLength) {
    return text;
  }
  const cut = text.slice(0, maxLength);
  const lastSpace = cut.lastIndexOf(" ");
  return `${(lastSpace > maxLength / 2 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}
