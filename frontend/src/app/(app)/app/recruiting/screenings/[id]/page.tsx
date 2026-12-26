import { Suspense } from "react";
import type { Metadata } from "next";

import { Scorecard } from "@/components/recruiting/screening/scorecard";
import { ScorecardSkeleton } from "@/components/recruiting/screening/scorecard-skeleton";

export const metadata: Metadata = {
  title: "Scorecard",
};

type Params = Promise<{ id: string }>;

/**
 * One applicant's AI scorecard beside the resume it quotes. It streams from
 * the server per request, and needs no script to read: each quote is a plain
 * link to its highlight in the resume.
 */
export default function ScorecardPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <Suspense fallback={<ScorecardSkeleton />}>
        <Scorecard params={params} />
      </Suspense>
    </div>
  );
}
