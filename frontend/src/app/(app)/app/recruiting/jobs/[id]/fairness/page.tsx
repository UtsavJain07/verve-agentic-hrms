import type { Metadata } from "next";

import { JobPageHeader } from "@/components/recruiting/job-tabs/job-page-header";
import { FairnessLoader } from "@/components/recruiting/fairness/fairness-loader";

export const metadata: Metadata = {
  title: "Fairness",
};

type Params = Promise<{ id: string }>;

/**
 * A counterfactual audit of one job's screenings. The frame is part of the
 * prerendered page; the audit loads in the browser once the page has, and
 * checks the viewer's role there.
 */
export default function FairnessPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <JobPageHeader
        params={params}
        current="fairness"
        title="Fairness"
        description="Does a score move when only a name, a college or a city changes? The audit swaps one at a time and compares the change with the noise of screening the same resume twice."
      />
      <div className="max-w-4xl">
        <FairnessLoader />
      </div>
    </div>
  );
}
