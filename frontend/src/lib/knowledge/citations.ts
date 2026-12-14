import type { CitationEvent, SentenceCitation } from "./ask-events";
import { passageHref, type Highlight } from "./passage-url";

/*
 * Citations as the answer shows them. A released sentence ends with the
 * numbers of the sources it rests on ("... carried forward [1]."); each
 * number becomes a chip that opens its source at the supporting sentence.
 */

/** A run of a sentence's text, or a group of citation numbers that stood together in it ("[1][2]"). */
export type SentencePart = { kind: "text"; text: string } | { kind: "cite"; numbers: number[] };

/** One group of markers, "[1]", "[1, 2]" or "[1][2]", with the space before it. */
const MARKER_GROUP = /\s*((?:\[\d+(?:\s*,\s*\d+)*\])+)/g;

function numbersIn(group: string): number[] {
  const numbers = (group.match(/\d+/g) ?? []).map(Number).filter((n) => Number.isSafeInteger(n) && n > 0);
  return [...new Set(numbers)];
}

/**
 * A sentence split into its text and its citation groups, in order. When the
 * text carries no markers but the sentence has citations, they follow the
 * text as one group, so every cited source still gets its chip.
 */
export function sentenceParts(text: string, citations: readonly SentenceCitation[] = []): SentencePart[] {
  const parts: SentencePart[] = [];
  let last = 0;
  for (const match of text.matchAll(MARKER_GROUP)) {
    const numbers = numbersIn(match[1] ?? "");
    if (numbers.length === 0) {
      continue;
    }
    if (match.index > last) {
      parts.push({ kind: "text", text: text.slice(last, match.index) });
    }
    parts.push({ kind: "cite", numbers });
    last = match.index + match[0].length;
  }
  if (last < text.length) {
    parts.push({ kind: "text", text: text.slice(last) });
  }
  if (!parts.some((part) => part.kind === "cite") && citations.length > 0) {
    parts.push({ kind: "cite", numbers: [...new Set(citations.map((citation) => citation.n))] });
  }
  return parts;
}

const LONG_DATE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

/** "2026-04-01" -> "1 April 2026"; anything that is not a date comes back as it was. */
export function formatEffectiveDate(isoDate: string): string {
  const time = Date.parse(`${isoDate.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(time) ? isoDate : LONG_DATE.format(time);
}

/** The fields of a source the chips, popovers and cards show. */
export type SourceFields = Pick<CitationEvent, "n" | "chunk_id" | "version_id" | "document_id" | "title" | "version_number" | "effective_from" | "section_path" | "page">;

/** "v2 · in force from 1 April 2026". */
export function versionLine(source: SourceFields): string {
  return `v${source.version_number} · in force from ${formatEffectiveDate(source.effective_from)}`;
}

/** "Sick leave › Carry forward · page 3", or null when the passage has neither a section nor a page. */
export function placeLine(source: SourceFields): string | null {
  const parts = [source.section_path.join(" › "), source.page === null ? "" : `page ${source.page}`].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : null;
}

/** The chip's name for screen readers: "Source 1: Leave policy, version 2". */
export function chipLabel(n: number, source: SourceFields | undefined): string {
  return source === undefined ? `Source ${n}` : `Source ${n}: ${source.title}, version ${source.version_number}`;
}

/** The link that opens a source at its passage, the supporting sentence marked when it is known. */
export function sourceHref(source: SourceFields, highlight: Highlight | null = null): string {
  return passageHref({ documentId: source.document_id, versionId: source.version_id, chunkId: source.chunk_id, highlight });
}

/** The citation of source `n` in a sentence's list, if the sentence cites it. */
export function citationFor(citations: readonly SentenceCitation[], n: number): SentenceCitation | undefined {
  return citations.find((citation) => citation.n === n);
}
