import type { ChunkView, TextRange } from "./types";

/*
 * The viewer's marks over the text, as geometry: where each passage starts
 * and ends, where two passages overlap (the sentence the next passage
 * repeats from the one before), where each passage's ordinal tile goes, and
 * which characters a citation marks. The text is cut at every one of those
 * points into segments, each knowing the passages that cover it; the page
 * then draws each block's text one piece at a time.
 */

export interface Segment extends TextRange {
  /** Positions, in the passages list, of the passages covering this stretch: two where they overlap. */
  chunks: readonly number[];
  /** Positions of the passages that repeat this stretch at their start: a table's header row, for each later part of a split table. */
  repeats: readonly number[];
  highlighted: boolean;
}

export interface OverlayLayout {
  segments: Segment[];
  /** Where each passage's ordinal tile goes: the first of its characters the page shows (by passage position); null when none is. */
  tileAt: (number | null)[];
  /** The first character of the cited span the page shows, to scroll to and focus; null without one. */
  highlightAt: number | null;
}

/** The first visible position of `range`: where it starts, or where the next shown stretch of text starts within it. */
export function firstVisible(runs: readonly TextRange[], range: TextRange): number | null {
  // Runs are in reading order and never overlap; find the first that ends after the range starts.
  let low = 0;
  let high = runs.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if ((runs[middle]?.end ?? 0) <= range.start) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }
  for (let index = low; index < runs.length; index += 1) {
    const run = runs[index];
    if (run === undefined || run.start >= range.end) {
      break;
    }
    const at = Math.max(run.start, range.start);
    if (at < run.end) {
      return at;
    }
  }
  return null;
}

/**
 * The stretch each passage repeats at its start, or null. A table too long
 * for one passage is split between rows, and every part after the first
 * starts with the table's header row again (`leadChars` is that row and its
 * line end). The text holds the row once, at the top of the table, so that
 * is where the repeat is drawn.
 */
export function leadRanges(chunks: readonly ChunkView[], tables: readonly TextRange[]): (TextRange | null)[] {
  return chunks.map((chunk) => {
    if (chunk.leadChars <= 1) {
      return null;
    }
    const table = tables.find((candidate) => candidate.start < chunk.start && chunk.start < candidate.end);
    if (table === undefined) {
      return null;
    }
    const end = Math.min(table.start + chunk.leadChars - 1, chunk.start);
    return table.start < end ? { start: table.start, end } : null;
  });
}

/** The passage clipped to the text; null when nothing of it is left. */
function clip(chunk: ChunkView, length: number): TextRange | null {
  const start = Math.max(0, chunk.start);
  const end = Math.min(length, chunk.end);
  return start < end ? { start, end } : null;
}

/** Positions of the ranges that hold all of [start, end). */
function covering(ranges: readonly (TextRange | null)[], start: number, end: number): number[] {
  return ranges.flatMap((range, index) => (range !== null && range.start <= start && end <= range.end ? [index] : []));
}

/**
 * Cuts the text into segments at every passage boundary, repeated header
 * row, ordinal tile and highlight edge. `runs` are the stretches the page
 * shows (see blocks.visibleRuns); `chunks` is null while the passages are
 * hidden; `leads` are the passages' repeated rows (see leadRanges).
 */
export function overlayLayout(
  textLength: number,
  runs: readonly TextRange[],
  chunks: readonly ChunkView[] | null,
  highlight: TextRange | null,
  leads: readonly (TextRange | null)[] = [],
): OverlayLayout {
  const shown = runs.filter((run) => run.start < run.end);
  const spans = (chunks ?? []).map((chunk) => clip(chunk, textLength));
  const tileAt = spans.map((span) => (span === null ? null : firstVisible(shown, span)));
  const cited = highlight !== null && highlight.start < highlight.end && highlight.start >= 0 && highlight.end <= textLength ? highlight : null;
  const highlightAt = cited === null ? null : firstVisible(shown, cited);

  const cuts = new Set<number>([0, textLength]);
  for (const span of spans) {
    if (span !== null) {
      cuts.add(span.start);
      cuts.add(span.end);
    }
  }
  for (const at of [...tileAt, highlightAt]) {
    if (at !== null) {
      cuts.add(at);
    }
  }
  const repeated = chunks === null ? [] : leads.map((lead) => (lead === null ? null : { start: Math.max(0, lead.start), end: Math.min(textLength, lead.end) }));
  for (const range of [...repeated, cited]) {
    if (range !== null) {
      cuts.add(range.start);
      cuts.add(range.end);
    }
  }
  const points = [...cuts].sort((a, b) => a - b);

  // Passages by where they start, entering the sweep as it reaches them.
  const byStart = spans.flatMap((span, index) => (span === null ? [] : [{ index, ...span }])).sort((a, b) => a.start - b.start || a.index - b.index);
  let next = 0;
  let active: { index: number; start: number; end: number }[] = [];
  const segments: Segment[] = [];
  for (let point = 0; point + 1 < points.length; point += 1) {
    const start = points[point] ?? 0;
    const end = points[point + 1] ?? textLength;
    while (next < byStart.length && (byStart[next]?.start ?? Infinity) <= start) {
      const entering = byStart[next];
      if (entering !== undefined) {
        active.push(entering);
      }
      next += 1;
    }
    active = active.filter((span) => span.end > start);
    segments.push({
      start,
      end,
      chunks: active.map((span) => span.index).sort((a, b) => a - b),
      repeats: covering(repeated, start, end),
      highlighted: cited !== null && start >= cited.start && end <= cited.end,
    });
  }
  return { segments, tileAt, highlightAt };
}

/** The segments inside one run of text, cut to its edges: the pieces the page draws for it. */
export function piecesIn(segments: readonly Segment[], run: TextRange): Segment[] {
  let low = 0;
  let high = segments.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if ((segments[middle]?.end ?? 0) <= run.start) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }
  const pieces: Segment[] = [];
  for (let index = low; index < segments.length; index += 1) {
    const segment = segments[index];
    if (segment === undefined || segment.start >= run.end) {
      break;
    }
    const start = Math.max(segment.start, run.start);
    const end = Math.min(segment.end, run.end);
    if (start < end) {
      pieces.push({ ...segment, start, end });
    }
  }
  return pieces;
}

/** Passages cycle through the eight department hues, so neighbours never share one. */
export function chunkHue(ordinal: number): number {
  return ((ordinal % 8) + 8) % 8;
}
