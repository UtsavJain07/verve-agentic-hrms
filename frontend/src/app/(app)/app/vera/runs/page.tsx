import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { RunsLoader } from "@/components/copilot/inspector/runs-loader";

export const metadata: Metadata = {
  title: "Vera's runs",
};

/**
 * Vera's runs: each request, how it went and what it spent, opening into the
 * Run Inspector. Everyone sees their own, admins everyone's. The heading is
 * part of the prerendered page; the list loads in the browser.
 */
export default function RunsPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <Link href="/app/vera" className="inline-flex w-fit items-center gap-1.5 py-1 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          Back to Vera
        </Link>
        <p className="eyebrow enter-rise">Vera</p>
        <h1 className="text-3xl text-fg">Runs</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Every request to Vera, newest first: how it was routed, how it ended, and the model calls, tokens and time it took.
          Open one to see it step by step.
        </p>
      </header>
      <RunsLoader />
    </div>
  );
}
