"use client";

import { useMutation } from "@tanstack/react-query";
import { CircleAlert, LoaderCircle, ShieldAlert, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";
import { unwrap } from "@/lib/api/request";
import { brokenTileIndex, chainVerdict } from "@/lib/audit/format";
import { toDisplayProblem } from "@/lib/problem";

import { CHAIN_TILES, ChainTiles } from "./chain-tiles";

/** The verdict in words, announced to screen readers when it changes. */
function Verdict({ check }: { check: ReturnType<typeof useVerifyChain> }) {
  if (check.isPending) {
    return <span className="text-md text-fg-muted">Recomputing every hash…</span>;
  }
  if (check.isError) {
    const problem = toDisplayProblem(check.error);
    return (
      <span className="flex items-start gap-2 text-md text-fg">
        <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
        The check did not run. {problem.detail ?? problem.title}
      </span>
    );
  }
  if (!check.data) {
    return <span className="text-md text-fg-muted">Not checked since this page opened.</span>;
  }
  const verdict = chainVerdict(check.data);
  const Icon = verdict.ok ? ShieldCheck : ShieldAlert;
  return (
    <span className="flex flex-col items-start gap-2">
      <Badge tone={verdict.ok ? "success" : "danger"}>
        <Icon aria-hidden />
        {verdict.headline}
      </Badge>
      <span className="text-md text-fg">{verdict.detail}</span>
    </span>
  );
}

/** Runs the chain check on demand; a GET, but nothing is worth caching about it. */
function useVerifyChain() {
  return useMutation({ mutationFn: () => unwrap(api.GET("/audit/verify")) });
}

/**
 * The tamper check. Every event stores a hash that covers its own contents
 * and the hash of the event before it, so changing or deleting any event
 * breaks every link after it. "Verify chain" asks the API to recompute them
 * all and shows where, if anywhere, the chain breaks.
 */
export function VerifyChain() {
  const check = useVerifyChain();
  const result = check.data;

  let state: Parameters<typeof ChainTiles>[0]["state"] = { kind: "idle" };
  if (check.isPending) {
    state = { kind: "checking" };
  } else if (result) {
    state = { kind: "done", broken: brokenTileIndex(result, CHAIN_TILES) };
  }

  return (
    <section aria-labelledby="tamper-check" className="glaze flex flex-col gap-5 rounded-card p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex max-w-prose flex-col gap-1.5">
          <h2 id="tamper-check" className="text-xl text-fg">
            Tamper check
          </h2>
          <p className="text-md text-fg-muted">
            Each event carries a hash of its own contents and of the event before it, so changing or deleting any event breaks
            the chain from that point on.
          </p>
        </div>
        <Button onClick={() => check.mutate()} disabled={check.isPending}>
          {check.isPending ? (
            <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />
          ) : (
            <ShieldCheck aria-hidden />
          )}
          {check.isPending ? "Verifying…" : result ? "Verify again" : "Verify chain"}
        </Button>
      </div>
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:gap-6">
        {/* A new result replays the lock-in from the start. */}
        <ChainTiles key={result?.verified_at ?? "none"} state={state} />
        <p role="status" className="min-w-0 flex-1">
          <Verdict check={check} />
        </p>
      </div>
    </section>
  );
}
