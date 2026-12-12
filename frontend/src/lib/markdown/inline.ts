/*
 * The inline level of Verve's Markdown subset: bold, italic, inline code and
 * links to https: or mailto: addresses. Everything else stays text, exactly
 * as written. Emphasis follows CommonMark's delimiter rules (so "snake_case"
 * stays plain and "**bold *and italic***" nests), using its delimiter stack:
 * every character is looked at a bounded number of times, so even a
 * 20,000-character post of stray asterisks parses in linear time.
 */

export type Inline =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "emphasis"; children: Inline[] }
  | { kind: "strong"; children: Inline[] }
  | { kind: "link"; href: string; children: Inline[] };

/** Longer link targets are not links; it also bounds the work a stray "](" can cause. */
const MAX_URL_LENGTH = 2048;

/** Emphasis nested deeper than this keeps its text but loses the extra wrappers. */
const MAX_EMPHASIS_DEPTH = 16;

const ASCII_PUNCTUATION = /^[!-/:-@[-`{-~]$/;
const UNICODE_WHITESPACE = /^\s$/u;
const UNICODE_PUNCTUATION = /^[\p{P}\p{S}]$/u;
/** Characters that may start something other than plain text. */
const SPECIAL = /[\\`*_[\]!]/g;
/** Control characters and spaces: never part of a link target that is let through. */
const UNSAFE_URL_CHARACTERS = /[\u0000- \u007f-\u009f]/u;
const ALLOWED_SCHEME = /^(?:https|mailto):/i;

/**
 * The link target when it is an absolute https: or mailto: address, else
 * null. javascript:, data:, http:, relative and protocol-relative targets are
 * refused, and so is anything with spaces or control characters (browsers
 * strip some of them, which is how "java\tscript:" gets past naive checks).
 */
export function safeHref(url: string): string | null {
  if (UNSAFE_URL_CHARACTERS.test(url) || !ALLOWED_SCHEME.test(url)) {
    return null;
  }
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  return parsed.protocol === "https:" || parsed.protocol === "mailto:" ? parsed.href : null;
}

type NodeKind = Inline["kind"];

/** A piece of the result while it is being built: a doubly linked list, so emphasis can wrap a run of nodes in one step. */
interface Node {
  kind: NodeKind;
  text: string;
  href: string;
  firstChild: Node | null;
  lastChild: Node | null;
  previous: Node | null;
  next: Node | null;
}

/** A run of "*" or "_" that may open or close emphasis. */
interface Delimiter {
  /** The text node holding the run's characters not used yet. */
  node: Node;
  char: "*" | "_";
  /** Characters of the run not used yet. */
  count: number;
  /** The run's length as written, for CommonMark's rule of three. */
  length: number;
  canOpen: boolean;
  canClose: boolean;
  previous: Delimiter | null;
  next: Delimiter | null;
}

/** A "[" (or "![") waiting for its "]". */
interface Bracket {
  node: Node;
  /** The top of the delimiter stack when the bracket opened: emphasis inside link text stops there. */
  delimiterBottom: Delimiter | null;
  /** "![" would be an image, which this subset shows as text. */
  image: boolean;
  /** Links made before this bracket opened; a link made since means this one cannot be a link (no links in links). */
  linksBefore: number;
  previous: Bracket | null;
}

function createNode(kind: NodeKind, text = ""): Node {
  return { kind, text, href: "", firstChild: null, lastChild: null, previous: null, next: null };
}

/** Takes `node` out of the list it is in (always one with sentinels at both ends). */
function unlink(node: Node): void {
  if (node.previous) {
    node.previous.next = node.next;
  }
  if (node.next) {
    node.next.previous = node.previous;
  }
  node.previous = null;
  node.next = null;
}

/** Moves the nodes strictly between `start` and `end` into `wrapper`, which takes their place. */
function wrapBetween(start: Node, end: Node, wrapper: Node): void {
  const first = start.next;
  const last = end.previous;
  if (first !== null && last !== null && first !== end) {
    wrapper.firstChild = first;
    wrapper.lastChild = last;
    first.previous = null;
    last.next = null;
  }
  start.next = wrapper;
  wrapper.previous = start;
  wrapper.next = end;
  end.previous = wrapper;
}

/** The character before `index`, whole even when it is an emoji (two UTF-16 units); start of text counts as a space. */
function charBefore(source: string, index: number): string {
  if (index <= 0) {
    return " ";
  }
  const code = source.charCodeAt(index - 1);
  const isLowSurrogate = code >= 0xdc00 && code <= 0xdfff;
  return isLowSurrogate && index >= 2 ? source.slice(index - 2, index) : source.charAt(index - 1);
}

/** The character at `index`, whole even when it is an emoji; end of text counts as a space. */
function charAt(source: string, index: number): string {
  if (index >= source.length) {
    return " ";
  }
  const point = source.codePointAt(index) ?? 32;
  return String.fromCodePoint(point);
}

/** Whether a "*" and a "_" run can pair, per CommonMark (including the rule of three, so "*a**b*" is not misread). */
function canPair(opener: Delimiter, closer: Delimiter): boolean {
  if (opener.char !== closer.char || !opener.canOpen) {
    return false;
  }
  const eitherCouldBeBoth = opener.canClose || closer.canOpen;
  const sumIsMultipleOfThree = (opener.length + closer.length) % 3 === 0;
  const bothAreMultiplesOfThree = opener.length % 3 === 0 && closer.length % 3 === 0;
  return !(eitherCouldBeBoth && sumIsMultipleOfThree && !bothAreMultiplesOfThree);
}

/**
 * Where each run of backticks starts, by length, so a code span finds its
 * closing run without scanning the rest of the text again and again.
 */
class BacktickRuns {
  private readonly startsByLength = new Map<number, number[]>();

  constructor(source: string) {
    let index = source.indexOf("`");
    while (index !== -1) {
      let length = 1;
      while (source[index + length] === "`") {
        length += 1;
      }
      const starts = this.startsByLength.get(length) ?? [];
      starts.push(index);
      this.startsByLength.set(length, starts);
      index = source.indexOf("`", index + length);
    }
  }

  /** Where the first run of exactly `length` backticks at or after `from` starts, or null. */
  find(length: number, from: number): number | null {
    const starts = this.startsByLength.get(length);
    if (starts === undefined) {
      return null;
    }
    let low = 0;
    let high = starts.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (starts[middle]! < from) {
        low = middle + 1;
      } else {
        high = middle;
      }
    }
    return starts[low] ?? null;
  }
}

/** The target in "(target)" right after a "]", or null when what follows is not a plain link target. */
function readDestination(source: string, position: number): { url: string; end: number } | null {
  if (source[position] !== "(") {
    return null;
  }
  let index = position + 1;
  while (source[index] === " ") {
    index += 1;
  }
  const start = index;
  let depth = 0;
  let url = "";
  while (index < source.length && index - start <= MAX_URL_LENGTH) {
    const char = source[index]!;
    const next = source[index + 1];
    if (char === "\\" && next !== undefined && ASCII_PUNCTUATION.test(next)) {
      url += next;
      index += 2;
      continue;
    }
    if (char === ")" && depth === 0) {
      break;
    }
    if (char === " " || char === "\n") {
      break;
    }
    if (char === "(") {
      depth += 1;
    } else if (char === ")") {
      depth -= 1;
    }
    url += char;
    index += 1;
  }
  while (source[index] === " ") {
    index += 1;
  }
  if (source[index] !== ")" || url === "" || index - start > MAX_URL_LENGTH) {
    return null;
  }
  return { url, end: index + 1 };
}

class InlineParser {
  private readonly source: string;
  private readonly backticks: BacktickRuns;
  /** Sentinels at both ends of the result list, so linking and unlinking never meets a null. */
  private readonly head = createNode("text");
  private readonly tail = createNode("text");
  private position = 0;
  /** Plain text read but not yet stored as a node. */
  private pending = "";
  private delimiterTop: Delimiter | null = null;
  private bracketTop: Bracket | null = null;
  private links = 0;

  constructor(source: string) {
    this.source = source;
    this.backticks = new BacktickRuns(source);
    this.head.next = this.tail;
    this.tail.previous = this.head;
  }

  parse(): Inline[] {
    while (this.position < this.source.length) {
      const char = this.source[this.position];
      if (char === "\\") {
        this.readEscape();
      } else if (char === "`") {
        this.readCodeSpan();
      } else if (char === "*" || char === "_") {
        this.readDelimiterRun(char);
      } else if (char === "[") {
        this.openBracket(false);
      } else if (char === "!" && this.source[this.position + 1] === "[") {
        this.openBracket(true);
      } else if (char === "]") {
        this.closeBracket();
      } else {
        this.readText();
      }
    }
    this.flushText();
    this.processEmphasis(null);
    return toInlines(this.head.next, this.tail, 0);
  }

  private append(node: Node): Node {
    const last = this.tail.previous!;
    last.next = node;
    node.previous = last;
    node.next = this.tail;
    this.tail.previous = node;
    return node;
  }

  private flushText(): void {
    if (this.pending !== "") {
      this.append(createNode("text", this.pending));
      this.pending = "";
    }
  }

  /** Plain characters up to the next one that may mean something. */
  private readText(): void {
    SPECIAL.lastIndex = this.position + 1;
    const match = SPECIAL.exec(this.source);
    const end = match === null ? this.source.length : match.index;
    this.pending += this.source.slice(this.position, end);
    this.position = end;
  }

  /** "\*" is a literal asterisk; a backslash before anything else is just a backslash. */
  private readEscape(): void {
    const next = this.source[this.position + 1];
    if (next !== undefined && ASCII_PUNCTUATION.test(next)) {
      this.pending += next;
      this.position += 2;
    } else {
      this.pending += "\\";
      this.position += 1;
    }
  }

  /** `code`: everything up to a run of the same number of backticks, taken literally. */
  private readCodeSpan(): void {
    const start = this.position;
    let length = 0;
    while (this.source[start + length] === "`") {
      length += 1;
    }
    const closer = this.backticks.find(length, start + length);
    if (closer === null) {
      this.pending += "`".repeat(length);
      this.position = start + length;
      return;
    }
    let text = this.source.slice(start + length, closer).replace(/\n/g, " ");
    // "`` `x` ``": one space on each side is padding, so a backtick can start or end the code.
    if (text.length >= 2 && text.startsWith(" ") && text.endsWith(" ") && text.trim() !== "") {
      text = text.slice(1, -1);
    }
    this.flushText();
    this.append(createNode("code", text));
    this.position = closer + length;
  }

  /** A run of "*" or "_": text for now, and a delimiter if it could open or close emphasis. */
  private readDelimiterRun(char: "*" | "_"): void {
    const start = this.position;
    let end = start;
    while (this.source[end] === char) {
      end += 1;
    }
    const before = charBefore(this.source, start);
    const after = charAt(this.source, end);
    const spaceBefore = UNICODE_WHITESPACE.test(before);
    const spaceAfter = UNICODE_WHITESPACE.test(after);
    const punctuationBefore = UNICODE_PUNCTUATION.test(before);
    const punctuationAfter = UNICODE_PUNCTUATION.test(after);
    const leftFlanking = !spaceAfter && (!punctuationAfter || spaceBefore || punctuationBefore);
    const rightFlanking = !spaceBefore && (!punctuationBefore || spaceAfter || punctuationAfter);
    // An underscore inside a word ("snake_case") neither opens nor closes.
    const canOpen = char === "*" ? leftFlanking : leftFlanking && (!rightFlanking || punctuationBefore);
    const canClose = char === "*" ? rightFlanking : rightFlanking && (!leftFlanking || punctuationAfter);

    this.flushText();
    const node = this.append(createNode("text", this.source.slice(start, end)));
    if (canOpen || canClose) {
      const delimiter: Delimiter = { node, char, count: end - start, length: end - start, canOpen, canClose, previous: this.delimiterTop, next: null };
      if (this.delimiterTop) {
        this.delimiterTop.next = delimiter;
      }
      this.delimiterTop = delimiter;
    }
    this.position = end;
  }

  private openBracket(image: boolean): void {
    this.flushText();
    const node = this.append(createNode("text", image ? "![" : "["));
    this.bracketTop = { node, delimiterBottom: this.delimiterTop, image, linksBefore: this.links, previous: this.bracketTop };
    this.position += image ? 2 : 1;
  }

  /** A "]": the end of a link when "(target)" follows and the target is allowed; otherwise text. */
  private closeBracket(): void {
    this.position += 1;
    const opener = this.bracketTop;
    if (opener === null) {
      this.pending += "]";
      return;
    }
    this.bracketTop = opener.previous;
    const destination = opener.linksBefore === this.links ? readDestination(this.source, this.position) : null;
    if (destination === null) {
      this.pending += "]";
      return;
    }
    this.flushText();
    // A link needs words: without them it would have no name for screen readers.
    const hasWords = flatText(opener.node.next).trim() !== "";
    const href = opener.image || !hasWords ? null : safeHref(destination.url);
    if (href === null) {
      // Images, empty links and links to anywhere but https: or mailto: are shown exactly as written.
      this.pending += `]${this.source.slice(this.position, destination.end)}`;
      this.position = destination.end;
      return;
    }
    this.processEmphasis(opener.delimiterBottom);
    const link = createNode("link");
    link.href = href;
    wrapBetween(opener.node, this.tail, link);
    unlink(opener.node);
    this.links += 1;
    this.position = destination.end;
  }

  private removeDelimiter(delimiter: Delimiter): void {
    if (delimiter.previous) {
      delimiter.previous.next = delimiter.next;
    }
    if (delimiter.next) {
      delimiter.next.previous = delimiter.previous;
    } else {
      this.delimiterTop = delimiter.previous;
    }
  }

  private firstDelimiterAbove(bottom: Delimiter | null): Delimiter | null {
    let first: Delimiter | null = null;
    for (let current = this.delimiterTop; current !== null && current !== bottom; current = current.previous) {
      first = current;
    }
    return first;
  }

  /**
   * CommonMark's "process emphasis": pairs closers with the nearest opener
   * that may match, wraps what lies between in emphasis (one delimiter each)
   * or strong emphasis (two), and turns delimiters left over into text.
   * `openersBottom` remembers where a search already failed, so no stretch
   * of the stack is searched twice for the same kind of closer.
   */
  private processEmphasis(stackBottom: Delimiter | null): void {
    const openersBottom = new Map<string, Delimiter | null>();
    let closer = this.firstDelimiterAbove(stackBottom);
    while (closer !== null) {
      if (!closer.canClose) {
        closer = closer.next;
        continue;
      }
      const searchKey = `${closer.char}${closer.canOpen ? "+" : "-"}${closer.length % 3}`;
      const floor = openersBottom.get(searchKey) ?? stackBottom;
      let opener = closer.previous;
      while (opener !== null && opener !== stackBottom && opener !== floor && !canPair(opener, closer)) {
        opener = opener.previous;
      }
      if (opener === null || opener === stackBottom || opener === floor) {
        openersBottom.set(searchKey, closer.previous);
        const next: Delimiter | null = closer.next;
        if (!closer.canOpen) {
          this.removeDelimiter(closer);
        }
        closer = next;
        continue;
      }
      const used = opener.count >= 2 && closer.count >= 2 ? 2 : 1;
      opener.count -= used;
      closer.count -= used;
      opener.node.text = opener.node.text.slice(used);
      closer.node.text = closer.node.text.slice(used);
      wrapBetween(opener.node, closer.node, createNode(used === 2 ? "strong" : "emphasis"));
      // Delimiters inside the new emphasis can no longer pair with anything outside it.
      opener.next = closer;
      closer.previous = opener;
      if (opener.count === 0) {
        unlink(opener.node);
        this.removeDelimiter(opener);
      }
      if (closer.count === 0) {
        const next: Delimiter | null = closer.next;
        unlink(closer.node);
        this.removeDelimiter(closer);
        closer = next;
      }
    }
    while (this.delimiterTop !== null && this.delimiterTop !== stackBottom) {
      this.removeDelimiter(this.delimiterTop);
    }
  }
}

function pushText(inlines: Inline[], text: string): void {
  if (text === "") {
    return;
  }
  const last = inlines[inlines.length - 1];
  if (last?.kind === "text") {
    inlines[inlines.length - 1] = { kind: "text", text: last.text + text };
  } else {
    inlines.push({ kind: "text", text });
  }
}

/** All the text under `first` and its siblings, without any markup (for emphasis nested too deep to show). */
function flatText(first: Node | null): string {
  let text = "";
  const stack: (Node | null)[] = [first];
  while (stack.length > 0) {
    let current = stack.pop() ?? null;
    while (current !== null) {
      if (current.kind === "text" || current.kind === "code") {
        text += current.text;
      } else {
        // Finish this node's children before moving on to its next sibling.
        stack.push(current.next);
        current = current.firstChild;
        continue;
      }
      current = current.next;
    }
  }
  return text;
}

/** The finished result: nodes from `first` up to (not including) `stop`, as plain objects. */
function toInlines(first: Node | null, stop: Node | null, depth: number): Inline[] {
  const inlines: Inline[] = [];
  for (let current = first; current !== null && current !== stop; current = current.next) {
    if (current.kind === "text") {
      pushText(inlines, current.text);
    } else if (current.kind === "code") {
      inlines.push({ kind: "code", text: current.text });
    } else if (depth >= MAX_EMPHASIS_DEPTH) {
      pushText(inlines, flatText(current.firstChild));
    } else if (current.kind === "link") {
      inlines.push({ kind: "link", href: current.href, children: toInlines(current.firstChild, null, depth + 1) });
    } else {
      inlines.push({ kind: current.kind, children: toInlines(current.firstChild, null, depth + 1) });
    }
  }
  return inlines;
}

/** The inline content of one paragraph, heading or list item. */
export function parseInline(source: string): Inline[] {
  return new InlineParser(source).parse();
}

/** The words of some inline content, without any markup. */
export function inlineText(inlines: readonly Inline[]): string {
  return inlines.map((inline) => (inline.kind === "text" || inline.kind === "code" ? inline.text : inlineText(inline.children))).join("");
}
