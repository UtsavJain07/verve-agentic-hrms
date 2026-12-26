import type { Metadata } from "next";

import { JobPageHeader } from "@/components/recruiting/job-tabs/job-page-header";
import { ScreeningLoader } from "@/components/recruiting/screening/screening-loader";

export const metadata: Metadata = {
  title: "Screening",
};

type Params = Promise<{ id: string }>;

/**
 * One job's applicants screened against its approved rubric, best first.
 * The frame is part of the prerendered page; the screening loads in the
 * browser once the page has, and checks the viewer's role there.
 */
export default function ScreeningPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <JobPageHeader
        params={params}
        current="screening"
        title="Screening"
        description="Each resume is checked for text aimed at an AI, then scored per criterion with quotes from the resume. Only quotes found in the resume count."
      />
      <div className="max-w-5xl">
        <ScreeningLoader />
      </div>
    </div>
  );
}
