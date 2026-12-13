import type { Metadata } from "next";

import { InterviewsLoader } from "@/components/recruiting/interviews/interviews-loader";

export const metadata: Metadata = {
  title: "Interviews",
};

/**
 * The interviews the viewer sits on, and everyone's for people who hire.
 * The heading is part of the prerendered page; the lists load in the
 * browser once the page has.
 */
export default function InterviewsPage() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Hiring</p>
        <h1 className="text-3xl text-fg">Interviews</h1>
        <p className="max-w-prose text-md text-fg-muted">
          The interviews you sit on, coming up and past, with the scorecards still to write. Times are India Standard Time.
        </p>
      </header>
      <InterviewsLoader />
    </div>
  );
}
