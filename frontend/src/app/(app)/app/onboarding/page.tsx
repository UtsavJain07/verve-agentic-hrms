import type { Metadata } from "next";

import { BoardLoader } from "@/components/onboarding/board-loader";

export const metadata: Metadata = {
  title: "Onboarding",
};

/**
 * The onboarding board: the viewer's own open tasks, then a checklist per
 * person joining or leaving that the viewer may see. The heading is part of
 * the prerendered page; the board runs in the browser.
 */
export default function OnboardingPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Hiring</p>
        <h1 className="text-3xl text-fg">Onboarding</h1>
        <p className="max-w-prose text-md text-fg-muted">
          A checklist for everyone joining or leaving, with tasks for HR, IT, their manager and themselves. Your own open tasks come first.
        </p>
      </header>
      <BoardLoader />
    </div>
  );
}
