import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { PermissionGate } from "@/components/admin/permission-gate";
import { RunDetail, RunSkeleton } from "@/components/quality/run-detail";

export const metadata: Metadata = {
  title: "Evaluation run",
};

type Params = Promise<{ runId: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * One evaluation run's drill-down, for the people who look after the AI
 * features. The heading is part of the prerendered page; the run streams in
 * from the server and needs no script beyond the Copy button.
 */
export default function EvalRunPage({ params, searchParams }: { params: Params; searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <Link href="/app/admin/quality" className="inline-flex w-fit items-center gap-1.5 py-1 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          Quality
        </Link>
        <p className="eyebrow enter-rise">Quality</p>
        <h1 className="text-3xl text-fg">Evaluation run</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Every metric of one run with its interval, the items that failed and why, and where its numbers come from.
        </p>
      </header>
      <Suspense fallback={<RunSkeleton />}>
        <PermissionGate permission="ai.quality.read" refusal="Quality is for the people who look after the AI features.">
          <RunDetail params={params} searchParams={searchParams} />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
