/*
 * Links to one passage of a policy. A cited answer builds them, and the
 * policy's page reads them back to open the cited version, scroll the
 * passage into view and mark the sentence that supports the answer:
 *
 *   /app/knowledge/<document>?version=<version>&chunk=<passage>&hl=<start>-<end>
 *
 * Anyone can edit an address, so reading one trusts nothing: a value that is
 * missing or malformed is left out, and the page falls back to what it would
 * show without it.
 */

/** A span of a version's text, in characters: from `start` up to, but not including, `end`. */
export interface Highlight {
  start: number;
  end: number;
}

/** A passage to open: the policy, its version, the passage, and the span to mark in it, if one is known. */
export interface PassageTarget {
  documentId: string;
  versionId: string;
  chunkId: string;
  highlight: Highlight | null;
}

/** What a policy page's address asks for; each part is null when it is missing or malformed. */
export interface PassageParams {
  versionId: string | null;
  chunkId: string | null;
  highlight: Highlight | null;
}

/** Ids are UUIDs: anything else cannot name a version or a passage. */
const ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Two whole numbers, "120-184": no sign, no fraction, no spaces. */
const SPAN_PATTERN = /^(\d+)-(\d+)$/;

/** The address that opens a passage, its span marked when there is one. */
export function passageHref({ documentId, versionId, chunkId, highlight }: PassageTarget): string {
  const query = new URLSearchParams({ version: versionId, chunk: chunkId });
  if (highlight !== null) {
    query.set("hl", `${highlight.start}-${highlight.end}`);
  }
  return `/app/knowledge/${encodeURIComponent(documentId)}?${query.toString()}`;
}

function idFrom(value: string | null): string | null {
  return value !== null && ID_PATTERN.test(value) ? value : null;
}

/** The span in an `hl` value, or null unless it is two whole numbers with the start before the end. */
function highlightFrom(value: string | null): Highlight | null {
  const match = value === null ? null : SPAN_PATTERN.exec(value);
  if (match === null) {
    return null;
  }
  const start = Number(match[1]);
  const end = Number(match[2]);
  return Number.isSafeInteger(end) && start < end ? { start, end } : null;
}

/**
 * The version, passage and span a policy page's address asks for, read from
 * its query string (`useSearchParams()` in a page, or any URLSearchParams).
 */
export function parsePassageParams(searchParams: Pick<URLSearchParams, "get">): PassageParams {
  return {
    versionId: idFrom(searchParams.get("version")),
    chunkId: idFrom(searchParams.get("chunk")),
    highlight: highlightFrom(searchParams.get("hl")),
  };
}
