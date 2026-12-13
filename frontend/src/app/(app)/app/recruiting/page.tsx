import type { Metadata } from "next";

import { JobsLoader } from "@/components/recruiting/jobs/jobs-loader";

export const metadata: Metadata = {
  title: "Recruiting",
};

/**
 * Every job the viewer may see, with its candidates by stage. The heading is
 * part of the prerendered page; the jobs load in the browser once the page
 * has, and the viewer's role is checked there.
 */
export default function RecruitingPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Hiring</p>
        <h1 className="text-3xl text-fg">Recruiting</h1>
        <p className="max-w-2xl text-md text-fg-muted">Every job you can see, with its candidates by stage. Open a job for its pipeline.</p>
      </header>
      <JobsLoader />
    </div>
  );
}
