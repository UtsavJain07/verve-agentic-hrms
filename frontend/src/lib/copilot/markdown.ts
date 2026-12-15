import { cloneElement, isValidElement, type ReactNode } from "react";

/*
 * Vera's answer as Markdown. The API releases it one checked sentence at a
 * time, without the line breaks between them, so the text is put back
 * together here: sentences of one paragraph joined by a space, and a sentence
 * that starts a list item, a heading or a quote on a line of its own. Each
 * group of citation markers ("[1]", "[1, 2]", "[1][2]") is swapped for a
 * placeholder made of private-use characters, which Markdown leaves alone;
 * once the Markdown is rendered, `withMarks` puts a citation chip (and the
 * streaming caret) where each placeholder ended up.
 */

/** Private-use characters: they never appear in real text, and Markdown gives them no meaning. */
const OPEN = "\uE000";
const CLOSE = "\uE001";
const CARET = "\uE002";
const PRIVATE_USE = /[\uE000-\uE002]/g;

/** A group of markers, with the space before it. */
const MARKER_GROUP = /\s*((?:\[\d+(?:\s*,\s*\d+)*\])+)/g;
/** A placeholder: the numbers of one group, or the caret. */
const PLACEHOLDER = /\uE000([\d,]+)\uE001|\uE002/g;

/** A sentence that starts a block of its own: a list item, a heading or a quote. */
const LIST_ITEM = /^(?:[-*+]|\d{1,9}[.)])\s/;
const HEADING = /^#{3,4}\s/;
const QUOTE = /^>/;

type Kind = "list" | "heading" | "quote" | "text";

function kindOf(sentence: string): Kind {
  if (LIST_ITEM.test(sentence)) {
    return "list";
  }
  if (HEADING.test(sentence)) {
    return "heading";
  }
  return QUOTE.test(sentence) ? "quote" : "text";
}

/** What goes between two sentences: a space within a paragraph, one line break within a list or quote, a blank line between blocks. */
function separator(previous: Kind, next: Kind): string {
  if (previous === "text" && next === "text") {
    return " ";
  }
  if (previous === next && (next === "list" || next === "quote")) {
    return "\n";
  }
  return "\n\n";
}

/** The distinct citation numbers in a group of markers, in order. */
export function citationNumbers(group: string): number[] {
  const numbers = (group.match(/\d+/g) ?? []).map(Number).filter((n) => Number.isSafeInteger(n) && n > 0);
  return [...new Set(numbers)];
}

/**
 * One sentence with its marker groups turned into placeholders. A sentence
 * that cites sources without writing markers gets one group at its end, so
 * every cited source still has its chip.
 */
function markSentence(text: string, citations: readonly number[]): string {
  let marked = false;
  const withPlaceholders = text.replace(PRIVATE_USE, "").replace(MARKER_GROUP, (_whole, group: string) => {
    const numbers = citationNumbers(group);
    if (numbers.length === 0) {
      return "";
    }
    marked = true;
    return `${OPEN}${numbers.join(",")}${CLOSE}`;
  });
  return marked || citations.length === 0 ? withPlaceholders : `${withPlaceholders}${OPEN}${[...new Set(citations)].join(",")}${CLOSE}`;
}

export interface SentenceText {
  text: string;
  citations?: readonly number[];
}

/** The answer's Markdown, with placeholders for its citations and, while it streams, the caret at the very end. */
export function answerMarkdown(sentences: readonly SentenceText[], caret = false): string {
  let source = "";
  let previous: Kind | null = null;
  for (const sentence of sentences) {
    const text = sentence.text.trim();
    if (text === "") {
      continue;
    }
    const kind = kindOf(text);
    source += previous === null ? "" : separator(previous, kind);
    source += markSentence(text, sentence.citations ?? []);
    previous = kind;
  }
  return caret ? `${source}${CARET}` : source;
}

/** What `withMarks` draws in place of each placeholder. */
export interface MarkRenderers {
  citation: (numbers: number[], key: string) => ReactNode;
  caret: (key: string) => ReactNode;
}

function marksInText(text: string, render: MarkRenderers): ReactNode {
  if (!/[\uE000\uE002]/.test(text)) {
    return text;
  }
  const parts: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(PLACEHOLDER)) {
    if (match.index > last) {
      parts.push(text.slice(last, match.index));
    }
    const key = `mark-${match.index}`;
    parts.push(match[1] === undefined ? render.caret(key) : render.citation(citationNumbers(match[1]), key));
    last = match.index + match[0].length;
  }
  if (last < text.length) {
    parts.push(text.slice(last));
  }
  return parts;
}

/**
 * The rendered Markdown with each placeholder replaced: it walks the
 * elements and rebuilds only those whose text holds one. The Markdown
 * renderer makes plain elements whose children are text or more elements, so
 * a walk over `props.children` reaches every piece of text.
 */
export function withMarks(node: ReactNode, render: MarkRenderers): ReactNode {
  if (typeof node === "string") {
    return marksInText(node, render);
  }
  if (Array.isArray(node)) {
    return node.map((child: ReactNode) => withMarks(child, render));
  }
  if (isValidElement<{ children?: ReactNode }>(node) && node.props.children !== undefined) {
    return cloneElement(node, undefined, withMarks(node.props.children, render));
  }
  return node;
}

/** A sentence without its citation markers, one line of plain words: what is read aloud. */
export function withoutMarkers(text: string): string {
  return text.replace(PRIVATE_USE, "").replace(MARKER_GROUP, "").replace(/\s+/g, " ").trim();
}
