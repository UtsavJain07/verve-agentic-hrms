import type { PassageParams } from "./passage-url";
import { codePointIndexer } from "./offsets";
import type { ChunkView, TextRange } from "./types";

/*
 * The span a link to a passage asks the viewer to mark. An answer's link
 * names the sentence that supports it (`hl`), counted in the API's
 * characters; without one, the whole passage (`chunk`) is marked. A span
 * that does not fit the text is ignored: the address may be hand-edited, or
 * written for another version.
 */

/** The cited span in string indices of `text`, or null when the address names none that fits. */
export function citedRange(params: PassageParams, text: string, chunks: readonly ChunkView[] | null): TextRange | null {
  if (params.highlight !== null) {
    const indexOf = codePointIndexer(text);
    const start = indexOf(params.highlight.start);
    const end = indexOf(params.highlight.end);
    return start >= 0 && start < end && end <= text.length ? { start, end } : null;
  }
  const chunk = params.chunkId === null ? undefined : chunks?.find((candidate) => candidate.id === params.chunkId);
  if (chunk === undefined) {
    return null;
  }
  const start = Math.max(0, chunk.start);
  const end = Math.min(text.length, chunk.end);
  return start < end ? { start, end } : null;
}

/** The cited words, shortened for an announcement: "Unused sick leave does not carry…". */
export function citedExcerpt(text: string, range: TextRange, limit = 160): string {
  const words = text.slice(range.start, range.end).replace(/\s+/g, " ").trim();
  if (words.length <= limit) {
    return words;
  }
  const cut = words.lastIndexOf(" ", limit);
  return `${words.slice(0, cut > limit / 2 ? cut : limit)}…`;
}
