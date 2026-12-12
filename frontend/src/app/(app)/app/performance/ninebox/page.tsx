import type { Metadata } from "next";

import { NineBoxLoader } from "@/components/performance/ninebox-loader";
import { PerformanceHeader } from "@/components/performance/performance-header";

export const metadata: Metadata = {
  title: "9-box",
};

/**
 * Calibration on the 9-box for managers, HR and admins: performance across,
 * potential up. The heading is part of the prerendered page; the board runs
 * in the browser, where it also checks the viewer's role.
 */
export default function NineBoxPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <PerformanceHeader
        current="/app/performance/ninebox"
        title="9-box"
        description="Place each person by performance and potential. Drag a tile, or press Enter on it to choose a cell."
      />
      <NineBoxLoader />
    </div>
  );
}
