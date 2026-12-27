import type { McpCallStatus } from "@/lib/api/types";

/*
 * The calls your MCP clients made, as the activity feed lists them: when,
 * with which token, what was asked for and how it went. Verve keeps no
 * arguments or results of a call, so neither does the feed.
 */

/** How often the feed asks for new calls while the page is in view. */
export const ACTIVITY_POLL_MS = 5_000;

export const CALL_STATUS_LABELS: Record<McpCallStatus, string> = {
  ok: "Done",
  error: "Failed",
  denied: "Denied",
  refused: "Refused",
  input_required: "Asked you to confirm",
  approval_pending: "Waiting in your inbox",
  rate_limited: "Too many calls",
};

export const CALL_STATUS_TONES: Record<McpCallStatus, "success" | "danger" | "warning" | "ai" | "neutral"> = {
  ok: "success",
  error: "danger",
  denied: "danger",
  refused: "neutral",
  input_required: "ai",
  approval_pending: "warning",
  rate_limited: "warning",
};

const LATENCY = new Intl.NumberFormat("en-IN");

/** "12 ms" or "1,240 ms". */
export function latencyText(ms: number): string {
  return `${LATENCY.format(Math.max(0, Math.round(ms)))} ms`;
}
