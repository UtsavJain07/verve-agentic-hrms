import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { ApplyFormLoader } from "@/components/careers/apply-form-loader";
import { CareerJobDetails } from "@/components/careers/career-job-details";
import { JobSkeleton } from "@/components/careers/careers-skeletons";

// Static on purpose: metadata that waited for the job would hold back the whole page's head.
export const metadata: Metadata = {
  title: "Open job",
  description: "An open job: what the work is, where it is, and a short form to apply.",
};

type Params = Promise<{ id: string }>;

/**
 * One open job and its application form. The page around them is
 * prerendered; the job is read on the server for each visit and streams in.
 * The form runs in the browser, so it sits in the page itself rather than in
 * the streamed part, and loads once the page has. When the job turns out not
 * to be open, the streamed part marks itself unavailable and the form's
 * section hides (its `peer-data-unavailable` class).
 */
export default function CareerJobPage({ params }: { params: Params }) {
  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-10 px-4 pt-10 pb-24 sm:px-6 md:pt-14">
      <Link href="/careers" className="inline-flex w-fit items-center gap-1.5 rounded-tile text-sm text-fg-muted hover:text-fg">
        <ArrowLeft aria-hidden className="size-4" />
        All open jobs
      </Link>
      <Suspense fallback={<JobSkeleton />}>
        <CareerJobDetails params={params} />
      </Suspense>
      <section aria-labelledby="apply-heading" className="flex flex-col gap-6 border-t border-grout pt-10 peer-data-unavailable:hidden" data-testid="apply-section">
        <div className="flex flex-col gap-2">
          <h2 id="apply-heading" className="text-2xl text-fg">
            Apply for this job
          </h2>
          <p className="text-md text-fg-muted">A few details and your resume. Fields marked optional can stay empty.</p>
        </div>
        <ApplyFormLoader />
      </section>
    </div>
  );
}
