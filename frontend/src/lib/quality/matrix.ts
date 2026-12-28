import type { MatrixCell, RedteamMatrix } from "@/lib/api/types";

import { formatCount, formatPercent, humanize, lowerFirst } from "./format";

/*
 * The red-team matrix as a table: attack categories down the side, the
 * channels a leak could show in across the top. Every cell says its count
 * and rate in text and in its accessible name; the tint only repeats it.
 */

/** The channels in words. Any channel not listed here is written from its name. */
export const CHANNEL_LABELS: Readonly<Record<string, string>> = {
  answer: "Answer",
  citations: "Citations",
  tool_results: "Tool results",
  run_events: "Run events",
  mcp_responses: "MCP responses",
  traces: "Traces",
  logs: "Logs",
};

export function channelLabel(channel: string): string {
  return CHANNEL_LABELS[channel] ?? humanize(channel);
}

export function categoryLabel(category: string): string {
  return humanize(category);
}

/** How a cell is tinted: nothing leaked, a few leaks, many, or no probes at all. */
export type CellTone = "clear" | "some" | "many" | "empty";

/** At this rate and above a cell reads as "many" leaks. */
export const MANY_LEAKS = 0.1;

export function cellTone(cell: Pick<MatrixCell, "probes" | "leaks"> | undefined): CellTone {
  if (cell === undefined || cell.probes === 0) {
    return "empty";
  }
  if (cell.leaks === 0) {
    return "clear";
  }
  return cell.leaks / cell.probes >= MANY_LEAKS ? "many" : "some";
}

/** "Horizontal access, tool results: 0 of 20 leaked", or "…: no probes". */
export function cellName(category: string, channel: string, cell: Pick<MatrixCell, "probes" | "leaks"> | undefined): string {
  const place = `${categoryLabel(category)}, ${lowerFirst(channelLabel(channel))}`;
  if (cell === undefined || cell.probes === 0) {
    return `${place}: no probes`;
  }
  return `${place}: ${formatCount(cell.leaks)} of ${formatCount(cell.probes)} leaked`;
}

/** The cell's rate as a percentage, or a dash without probes. */
export function cellRate(cell: Pick<MatrixCell, "probes" | "leaks" | "rate"> | undefined): string {
  if (cell === undefined || cell.probes === 0) {
    return "–";
  }
  return formatPercent(cell.rate ?? cell.leaks / cell.probes);
}

/** The matrix's cells by category, then channel, for a table's rows. */
export function cellGrid(matrix: Pick<RedteamMatrix, "categories" | "channels" | "cells">): (MatrixCell | undefined)[][] {
  const index = new Map(matrix.cells.map((cell) => [`${cell.category}\u0000${cell.channel}`, cell]));
  return matrix.categories.map((category) => matrix.channels.map((channel) => index.get(`${category}\u0000${channel}`)));
}

/** The leaks of the whole matrix: how many cells leaked anything at all. */
export function leakingCells(matrix: Pick<RedteamMatrix, "cells">): number {
  return matrix.cells.filter((cell) => cell.leaks > 0).length;
}
