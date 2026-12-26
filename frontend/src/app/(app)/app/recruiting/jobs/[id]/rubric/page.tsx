import type { Metadata } from "next";

import { JobPageHeader } from "@/components/recruiting/job-tabs/job-page-header";
import { RubricLoader } from "@/components/recruiting/rubric/rubric-loader";

export const metadata: Metadata = {
  title: "Rubric",
};

type Params = Promise<{ id: string }>;

/**
 * What AI screening looks for in one job's applicants. The frame is part of
 * the prerendered page; the rubric and its editor load in the browser once
 * the page has, and check the viewer's role there.
 */
export default function RubricPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <JobPageHeader
        params={params}
        current="rubric"
        title="Rubric"
        description="What screening looks for: four to eight criteria with weights that add up to 100. HR drafts it, another HR person approves it, and only then does screening use it."
      />
      <div className="max-w-4xl">
        <RubricLoader />
      </div>
    </div>
  );
}
