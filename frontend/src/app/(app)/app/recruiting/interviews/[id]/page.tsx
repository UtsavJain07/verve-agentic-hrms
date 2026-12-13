import type { Metadata } from "next";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { InterviewLoader } from "@/components/recruiting/interviews/interview-loader";

export const metadata: Metadata = {
  title: "Interview",
};

/**
 * One interview, for its panel, the hiring manager, HR and admins. The
 * heading and the way back are part of the prerendered page; the interview,
 * the scorecard form and the panel's scorecards load in the browser.
 */
export default function InterviewPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <Link href="/app/recruiting/interviews" className="inline-flex w-fit items-center gap-1.5 text-sm text-fg-muted hover:text-fg">
          <ArrowLeft aria-hidden className="size-4" />
          Interviews
        </Link>
        <p className="eyebrow enter-rise">Hiring</p>
        <h1 className="text-3xl text-fg">Interview</h1>
      </header>
      <InterviewLoader />
    </div>
  );
}
