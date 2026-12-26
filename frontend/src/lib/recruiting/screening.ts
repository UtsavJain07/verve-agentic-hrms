import type { components } from "@/lib/api/schema";

/*
 * AI screening as the pages show it. A screening ranks and flags applicants
 * against the job's approved rubric for a person to review: it never moves,
 * rejects or hides anyone. Every score that counts rests on a quote found in
 * the resume; a criterion without one reads "No evidence" and scores 0.
 */

type Schemas = components["schemas"];

/**
 * An API type as a response delivers it: the typed client reads pairs such as
 * `[start, end]` as plain arrays, so these types do too.
 */
export type AsReceived<T> = T extends (infer E)[] ? AsReceived<E>[] : T extends object ? { [K in keyof T]: AsReceived<T[K]> } : T;

export type RecordSource = Schemas["RecordSource"];
export type ScreeningFlag = Schemas["ScreeningFlag"];
export type ScreeningBatch = Schemas["ScreeningBatch"];
export type ScreeningBatchStatus = Schemas["ScreeningBatchStatus"];
export type ScreeningSummary = Schemas["ScreeningSummary"];
export type ScreeningList = Schemas["ScreeningList"];
export type ScreeningCriterion = Schemas["ScreeningCriterion"];
export type EvidenceQuote = Schemas["EvidenceQuote"];
export type QuoteRejection = Schemas["QuoteRejection"];
export type ScreeningGuard = AsReceived<Schemas["ScreeningGuard"]>;
export type ScreeningProvenance = Schemas["ScreeningProvenance"];
export type Screening = AsReceived<Schemas["Screening"]>;

/** The highest total and criterion score. */
export const SCORE_MAX = 3;
/** How often a running batch is asked for its progress. */
export const BATCH_POLL_MS = 2_000;

/* Totals and scores */

/** The API's decimal total as a number, or null when there is none. */
export function parseTotal(total: string | null | undefined): number | null {
  if (total === null || total === undefined || total.trim() === "") {
    return null;
  }
  const value = Number(total);
  return Number.isFinite(value) ? Math.min(SCORE_MAX, Math.max(0, value)) : null;
}

/** "2.40". */
export function totalText(total: number): string {
  return total.toFixed(2);
}

/** "2.40 out of 3". */
export function totalLabel(total: number): string {
  return `${totalText(total)} out of ${SCORE_MAX}`;
}

/** How full each of the three tiles is for `total`: 2.4 fills two tiles and 40% of the third. */
export function tileFills(total: number, tiles = SCORE_MAX): number[] {
  const clamped = Math.min(tiles, Math.max(0, total));
  return Array.from({ length: tiles }, (_, index) => Math.min(1, Math.max(0, clamped - index)));
}

/** "2 out of 3". */
export function scoreLabel(score: number): string {
  return `${score} out of ${SCORE_MAX}`;
}

/* Flags */

export const FLAG_LABELS: Record<ScreeningFlag, string> = {
  injection_suspected: "Instructions aimed at AI",
  must_have_unmet: "Must-have unmet",
  parse_failed: "Resume not parsed",
  no_evidence_any: "No evidence at all",
  rationale_withheld: "Rationale withheld",
  guard_truncated: "Partly checked",
};

export const FLAG_DESCRIPTIONS: Record<ScreeningFlag, string> = {
  injection_suspected: "The resume holds text written to steer an AI. That text was set aside and never counts as evidence.",
  must_have_unmet: "A must-have criterion scored below 2. Nobody is rejected for it: review the evidence.",
  parse_failed: "The resume's details could not be read, so total experience is not stated.",
  no_evidence_any: "No quote could be found in the resume for any criterion.",
  rationale_withheld: "A rationale named a number the resume does not hold, so it is not shown.",
  guard_truncated: "The resume is long: only its first part was checked by the guard model. Every line was checked by the heuristics.",
};

export const FLAG_TONES: Record<ScreeningFlag, "danger" | "warning" | "neutral"> = {
  injection_suspected: "danger",
  must_have_unmet: "warning",
  parse_failed: "neutral",
  no_evidence_any: "neutral",
  rationale_withheld: "neutral",
  guard_truncated: "neutral",
};

/** The flags in the order a reviewer should read them: the warning about instructions first. */
export function orderedFlags(flags: readonly ScreeningFlag[]): ScreeningFlag[] {
  const order = Object.keys(FLAG_LABELS) as ScreeningFlag[];
  return [...new Set(flags)].sort((a, b) => order.indexOf(a) - order.indexOf(b));
}

/** Whether a screening's model calls came from the test model, so its scores are plumbing, not judgement. */
export function isTestModel(source: RecordSource | null | undefined): boolean {
  return source === "fake";
}

/* Ranking and batches */

/** One row of the ranked list: its rank among finished screenings (failed ones have none). */
export interface RankedScreening {
  rank: number | null;
  item: ScreeningSummary;
  total: number | null;
}

/** The list in the API's order (by total, then fewer flags, then who applied first), with ranks. */
export function rankScreenings(items: readonly ScreeningSummary[]): RankedScreening[] {
  let rank = 0;
  return items.map((item) => {
    const total = item.status === "done" ? parseTotal(item.total) : null;
    if (total === null) {
      return { rank: null, item, total: null };
    }
    rank += 1;
    return { rank, item, total };
  });
}

/** "Screen 20 applicants", "Screen 1 applicant". */
export function screenButtonLabel(eligible: number): string {
  return `Screen ${eligible} ${eligible === 1 ? "applicant" : "applicants"}`;
}

/** Whether a batch is still waiting or working, so its progress is worth asking for. */
export function isBatchOpen(batch: Pick<ScreeningBatch, "status"> | null | undefined): boolean {
  return batch?.status === "queued" || batch?.status === "running";
}

/** How far a batch has got, as whole percent of its applications (screened or failed). */
export function batchPercent(batch: Pick<ScreeningBatch, "done" | "failed" | "total">): number {
  if (batch.total <= 0) {
    return 0;
  }
  return Math.min(100, Math.round(((batch.done + batch.failed) / batch.total) * 100));
}

/** "Screening 12 of 20…", "Waiting to start…", "Screened 20 applicants", "Screened 18 of 20; 2 failed". */
export function batchStatusText(batch: Pick<ScreeningBatch, "status" | "done" | "failed" | "total">): string {
  switch (batch.status) {
    case "queued":
      return "Waiting to start…";
    case "running":
      return `Screening ${Math.min(batch.total, batch.done + batch.failed + 1)} of ${batch.total}…`;
    case "done":
      return `Screened ${batch.done} ${batch.done === 1 ? "applicant" : "applicants"}`;
    case "partial":
      return `Screened ${batch.done} of ${batch.total}; ${batch.failed} could not be screened`;
    case "failed":
      return "The screening could not run";
  }
}

/** The applications whose latest screening failed, to screen again. */
export function failedApplicationIds(items: readonly ScreeningSummary[]): string[] {
  return items.filter((item) => item.status === "failed").map((item) => item.application_id);
}

/* Evidence */

/** The anchor a quote's link jumps to: "q-c2-1" for criterion c2's first quote. */
export function quoteAnchorId(criterionId: string, ordinal: number): string {
  return `q-${criterionId}-${ordinal}`;
}

/** Why a quote does not count, in words. */
export const REJECTION_LABELS: Record<QuoteRejection, string> = {
  not_found: "not in the resume",
  too_short: "too short to check",
  quarantined: "inside text flagged as instructions",
};

/** A quote that does not count, with its reason: a fuzzy or exact one that was found always counts. */
export function rejectionOf(quote: Pick<EvidenceQuote, "verified" | "rejected_because">): string | null {
  if (quote.verified) {
    return null;
  }
  return REJECTION_LABELS[quote.rejected_because ?? "not_found"];
}

/** "Found word for word", "Found nearly word for word (94% alike)". */
export function matchText(quote: Pick<EvidenceQuote, "match" | "similarity">): string {
  if (quote.match === "fuzzy") {
    return quote.similarity === null ? "Found nearly word for word" : `Found nearly word for word (${Math.round(quote.similarity * 100)}% alike)`;
  }
  return quote.match === "exact" ? "Found word for word" : "Not found";
}

/** "6.5 years" from the API's decimal, or null. */
export function yearsText(totalYears: string | null): string | null {
  if (totalYears === null) {
    return null;
  }
  const years = Number(totalYears);
  return Number.isFinite(years) ? `${years} ${years === 1 ? "year" : "years"}` : null;
}

/* The resume with its highlights */

/**
 * Turns offsets counted in code points (as the API counts them) into string
 * indices (as JavaScript counts them, where a character outside the basic
 * plane takes two). Text without such characters needs no conversion.
 */
export function codePointIndexer(text: string): (offset: number) => number {
  if (!/[\uD800-\uDFFF]/.test(text)) {
    return (offset) => offset;
  }
  const indices: number[] = [];
  let index = 0;
  for (const character of text) {
    indices.push(index);
    index += character.length;
  }
  indices.push(index);
  return (offset) => indices[Math.max(0, Math.min(indices.length - 1, offset))] ?? text.length;
}

/** A verified quote's place in the text, as string indices `[start, end)`. */
export interface QuoteSpan {
  id: string;
  start: number;
  end: number;
}

/** A part of the resume: plain text (maybe inside a quarantined span), or a highlighted quote around its own parts. */
export type ResumeNode =
  | { kind: "text"; key: string; text: string; quarantined: boolean; quarantineStart: boolean }
  | { kind: "mark"; key: string; quoteId: string; anchorId: string | null; children: ResumeNode[] };

/** A quote, or the part of one that runs on past another quote it started inside. */
interface Piece {
  quoteId: string;
  anchor: boolean;
  start: number;
  end: number;
}

function byPosition(a: Piece, b: Piece): number {
  return a.start - b.start || b.end - a.end || Number(b.anchor) - Number(a.anchor) || a.quoteId.localeCompare(b.quoteId);
}

/** Ranges clamped to `[0, length)`, empty ones dropped, overlapping and touching ones merged. */
function mergedRanges(ranges: readonly (readonly [number, number])[], length: number): [number, number][] {
  const clamped = ranges
    .map(([start, end]): [number, number] => [Math.max(0, Math.min(length, start)), Math.max(0, Math.min(length, end))])
    .filter(([start, end]) => end > start)
    .sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged: [number, number][] = [];
  for (const [start, end] of clamped) {
    const last = merged.at(-1);
    if (last && start <= last[1]) {
      last[1] = Math.max(last[1], end);
    } else {
      merged.push([start, end]);
    }
  }
  return merged;
}

/**
 * The resume as nested parts: every verified quote becomes a highlight
 * around its own text, quotes inside quotes nest, and a quote that starts
 * inside another and runs past it is split there (the first part keeps the
 * anchor, so its link lands at its start). Text in a quarantined span is
 * marked as such, the first part of each span carrying its label. Offsets
 * outside the text are clamped and empty spans are dropped.
 */
export function resumeNodes(text: string, quotes: readonly QuoteSpan[], quarantined: readonly (readonly [number, number])[]): ResumeNode[] {
  const length = text.length;
  const zones = mergedRanges(quarantined, length);
  const pieces = quotes
    .map((quote): Piece => ({ quoteId: quote.id, anchor: true, start: Math.max(0, Math.min(length, quote.start)), end: Math.max(0, Math.min(length, quote.end)) }))
    .filter((piece) => piece.end > piece.start);

  function textNodes(from: number, to: number): ResumeNode[] {
    const nodes: ResumeNode[] = [];
    let position = from;
    const cut = (end: number, quarantinedPart: boolean, quarantineStart: boolean) => {
      if (end > position) {
        nodes.push({ kind: "text", key: `t${position}-${end}`, text: text.slice(position, end), quarantined: quarantinedPart, quarantineStart });
        position = end;
      }
    };
    for (const [start, end] of zones) {
      if (end <= position || start >= to) {
        continue;
      }
      cut(Math.max(position, start), false, false);
      cut(Math.min(to, end), true, position === start);
    }
    cut(to, false, false);
    return nodes;
  }

  function build(from: number, to: number, inRange: readonly Piece[]): ResumeNode[] {
    const nodes: ResumeNode[] = [];
    let position = from;
    let queue = [...inRange].sort(byPosition);
    while (queue.length > 0) {
      const [head, ...rest] = queue as [Piece, ...Piece[]];
      nodes.push(...textNodes(position, head.start));
      const inside: Piece[] = [];
      const after: Piece[] = [];
      for (const piece of rest) {
        if (piece.start >= head.end) {
          after.push(piece);
        } else if (piece.end <= head.end) {
          inside.push(piece);
        } else {
          inside.push({ ...piece, end: head.end });
          after.push({ quoteId: piece.quoteId, anchor: false, start: head.end, end: piece.end });
        }
      }
      nodes.push({
        kind: "mark",
        key: `m${head.start}-${head.end}-${head.quoteId}${head.anchor ? "" : "-rest"}`,
        quoteId: head.quoteId,
        anchorId: head.anchor ? head.quoteId : null,
        children: build(head.start, head.end, inside),
      });
      position = head.end;
      queue = after.sort(byPosition);
    }
    nodes.push(...textNodes(position, to));
    return nodes;
  }

  return build(0, length, pieces);
}

/** The verified quotes of a screening as spans in its text, with their anchor ids. */
export function quoteSpansOf(screening: Pick<Screening, "screened_text" | "criteria">): QuoteSpan[] {
  const index = codePointIndexer(screening.screened_text);
  return screening.criteria.flatMap((criterion) =>
    criterion.evidence
      .filter((quote) => quote.verified && quote.span_start !== null && quote.span_end !== null)
      .map((quote) => ({ id: quoteAnchorId(criterion.criterion_id, quote.ordinal), start: index(quote.span_start ?? 0), end: index(quote.span_end ?? 0) })),
  );
}

/** The quarantined spans of a screening's text, as string indices. */
export function quarantinedSpansOf(screening: Pick<Screening, "screened_text" | "guard">): [number, number][] {
  const index = codePointIndexer(screening.screened_text);
  return (screening.guard?.quarantined ?? []).map(([start = 0, end = 0]) => [index(start), index(end)]);
}

/* Copying a scorecard */

/** The scorecard as plain text, for notes: the total, the flags, and each criterion with its verified quotes. */
export function scorecardText(screening: Pick<Screening, "candidate" | "total" | "flags" | "criteria" | "rubric_revision">): string {
  const total = parseTotal(screening.total);
  const lines = [`${screening.candidate}: ${total === null ? "not screened" : totalLabel(total)} (rubric revision ${screening.rubric_revision})`];
  const flags = orderedFlags(screening.flags);
  if (flags.length > 0) {
    lines.push(`Flags: ${flags.map((flag) => FLAG_LABELS[flag]).join(", ")}`);
  }
  for (const criterion of screening.criteria) {
    const traits = [`weight ${criterion.weight}`, ...(criterion.must_have ? ["must-have"] : [])].join(", ");
    lines.push("", `${criterion.name} (${traits}): ${scoreLabel(criterion.score)}${criterion.no_evidence ? ", no evidence" : ""}`);
    for (const quote of criterion.evidence.filter((item) => item.verified)) {
      lines.push(`  “${quote.quote}”`);
    }
  }
  return lines.join("\n");
}
