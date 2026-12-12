import type { Metadata } from "next";

import { PerformanceHeader } from "@/components/performance/performance-header";
import { ReviewsLoader } from "@/components/performance/reviews-loader";

export const metadata: Metadata = {
  title: "Reviews",
};

/**
 * Review cycles: your self review, the assessments you write, and for HR
 * the cycles themselves. The heading is part of the prerendered page; the
 * reviews run in the browser.
 */
export default function ReviewsPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <PerformanceHeader
        current="/app/performance/reviews"
        title="Reviews"
        description="Each half year closes with a self review and your manager's assessment, both rated from 1 to 5."
      />
      <ReviewsLoader />
    </div>
  );
}
