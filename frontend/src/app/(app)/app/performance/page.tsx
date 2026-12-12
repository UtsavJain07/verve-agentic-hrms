import type { Metadata } from "next";

import { GoalsLoader } from "@/components/performance/goals-loader";
import { PerformanceHeader } from "@/components/performance/performance-header";

export const metadata: Metadata = {
  title: "Goals",
};

/**
 * Goals and their key results, as OKR cards: your own, your team's, or
 * (for HR) everyone's. The heading is part of the prerendered page; the
 * goals run in the browser.
 */
export default function GoalsPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <PerformanceHeader
        current="/app/performance"
        title="Goals"
        description="What you are working towards this half year, measured by key results you check in on as they move."
      />
      <GoalsLoader />
    </div>
  );
}
