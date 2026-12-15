import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { InspectorLoader } from "@/components/copilot/inspector/inspector-loader";

export const metadata: Metadata = {
  title: "Run",
};

/**
 * The Run Inspector: one of Vera's runs, step by step, for the person who
 * asked and for admins. The heading is part of the prerendered page; the run
 * loads in the browser once the page has.
 */
export default function RunPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <Link href="/app/vera/runs" className="inline-flex w-fit items-center gap-1.5 py-1 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          All runs
        </Link>
        <p className="eyebrow enter-rise">Vera</p>
        <h1 className="text-3xl text-fg">Run Inspector</h1>
        <p className="max-w-prose text-md text-fg-muted">
          How Vera worked through one request: the steps it took, the models and tools it called, what each check found, and
          what it spent.
        </p>
      </header>
      <InspectorLoader />
    </div>
  );
}
