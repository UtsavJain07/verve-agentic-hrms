import type { Metadata } from "next";

import { PlaygroundLoader } from "@/components/knowledge/playground/playground-loader";

export const metadata: Metadata = {
  title: "Search playground",
};

/**
 * How a question is searched, stage by stage, for the people who keep the
 * policies. The heading is part of the prerendered page; the playground runs
 * in the browser.
 */
export default function SearchPlaygroundPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Knowledge</p>
        <h1 className="text-3xl text-fg">Search playground</h1>
        <p className="max-w-prose text-md text-fg-muted">
          See how a question is searched: what search by meaning and by keywords each found, how they were fused and reranked, which passages an answer
          would cite, and whether the question would get an answer at all.
        </p>
      </header>
      <PlaygroundLoader />
    </div>
  );
}
