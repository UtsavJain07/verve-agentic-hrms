import type { Metadata } from "next";

import { LibraryLoader } from "@/components/knowledge/library/library-loader";

export const metadata: Metadata = {
  title: "Policies",
};

/**
 * The policy library: every policy the viewer may read, with what is in
 * force and what is coming. The heading is part of the prerendered page; the
 * library, and for the people who manage policies their uploads, load in the
 * browser.
 */
export default function PoliciesPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Knowledge</p>
        <h1 className="text-3xl text-fg">Policies</h1>
        <p className="max-w-prose text-md text-fg-muted">
          The policies that apply to you, each with the version in force today. Open one to read it, or ask a question and get answers with their sources.
        </p>
      </header>
      <LibraryLoader />
    </div>
  );
}
