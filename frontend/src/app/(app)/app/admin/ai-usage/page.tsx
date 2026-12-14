import type { Metadata } from "next";

import { UsageLoader } from "@/components/admin/ai-usage/usage-loader";

export const metadata: Metadata = {
  title: "AI usage",
};

/**
 * Today's model calls against their free limits. The heading is part of the
 * prerendered page; the card loads and refreshes in the browser, where it
 * also checks the viewer's role.
 */
export default function AiUsagePage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Admin</p>
        <h1 className="text-3xl text-fg">AI usage</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Every model call today against the providers&apos; free limits, with the share kept for people asking questions. Replayed calls and the stand-in models cost
          nothing and are counted apart.
        </p>
      </header>
      <UsageLoader />
    </div>
  );
}
