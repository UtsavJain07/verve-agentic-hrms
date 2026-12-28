"use client";

import { ExternalLink } from "lucide-react";

import { CopyButton } from "@/components/settings/copy-button";

/** A trace id as the tracing standard writes it: 32 lower-case hex digits. */
const TRACE_ID = /^[0-9a-f]{32}$/;

export interface TraceLinkTarget {
  href: string;
  /** The trace's id, the last part of its address; null when the address ends in something else. */
  traceId: string | null;
}

/**
 * Where the run's trace is, or null when there is none to open: no address,
 * or one that is not a web address (the link opens nothing else).
 */
export function traceLinkOf(traceUrl: string | null | undefined): TraceLinkTarget | null {
  if (!traceUrl) {
    return null;
  }
  let url: URL;
  try {
    url = new URL(traceUrl);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    return null;
  }
  const last = url.pathname.split("/").filter(Boolean).pop()?.toLowerCase() ?? "";
  return { href: url.href, traceId: TRACE_ID.test(last) ? last : null };
}

/**
 * The run's trace in Langfuse, opened in a new tab, and its id with Copy; for
 * viewers the API gives the address to, while spans are exported. Nothing
 * at all without one.
 */
export function TraceLink({ traceUrl }: { traceUrl: string | null | undefined }) {
  const target = traceLinkOf(traceUrl);
  if (target === null) {
    return null;
  }
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2" data-testid="trace-link">
      <a
        href={target.href}
        target="_blank"
        rel="noopener noreferrer"
        aria-label="Open this run's trace in Langfuse, opens in a new tab"
        className="inline-flex items-center gap-1.5 py-1 text-md text-terracotta underline-offset-4 hover:underline"
      >
        <ExternalLink aria-hidden className="size-4" />
        Open in Langfuse
      </a>
      {target.traceId !== null && (
        <>
          <code className="font-mono text-sm break-all text-fg-muted" data-testid="trace-id">
            <span className="sr-only">Trace </span>
            {target.traceId}
          </code>
          <CopyButton text={() => target.traceId ?? ""} what="the trace id" testId="copy-trace-id" />
        </>
      )}
    </div>
  );
}
