import type { Metadata } from "next";

import { AskLoader } from "@/components/knowledge/ask/ask-loader";

export const metadata: Metadata = {
  title: "Ask policies",
};

/**
 * Questions about the policies, answered only from the ones the viewer may
 * read, every sentence with its sources. The heading is part of the
 * prerendered page; the conversation runs in the browser.
 */
export default function AskPoliciesPage() {
  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Knowledge</p>
        <h1 className="text-3xl text-fg">Ask policies</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Ask in your own words. Vera answers only from the policies you can read, and every sentence links to the passage it comes from.
        </p>
      </header>
      <AskLoader />
    </div>
  );
}
