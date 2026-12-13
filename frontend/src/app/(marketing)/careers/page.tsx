import { Suspense } from "react";
import type { Metadata } from "next";

import { CareersJobs } from "@/components/careers/careers-jobs";
import { JobsSkeleton } from "@/components/careers/careers-skeletons";

export const metadata: Metadata = {
  title: "Careers",
  description: "The jobs open right now, newest first, each with a short form to apply.",
};

/**
 * The public careers page. The heading is prerendered; the open jobs are
 * read on the server for each visit and stream in once the API has answered.
 */
export default function CareersPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-10 px-4 pt-10 pb-24 sm:px-6 md:pt-14">
      <header className="flex flex-col gap-3">
        <p className="eyebrow">Careers</p>
        <h1 className="text-3xl text-fg sm:text-4xl">Open jobs</h1>
        <p className="max-w-2xl text-lg text-fg-muted">Every job open right now, newest first. Pick one to read about it and apply.</p>
      </header>
      <Suspense fallback={<JobsSkeleton />}>
        <CareersJobs />
      </Suspense>
    </div>
  );
}
