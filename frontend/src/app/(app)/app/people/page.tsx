import type { Metadata } from "next";

import { PeopleDirectory } from "@/components/people/people-directory";
import { PeopleViewsNav } from "@/components/people/people-views-nav";

export const metadata: Metadata = {
  title: "People",
};

/**
 * The people directory. The heading is part of the prerendered page; the
 * directory itself runs in the browser and fetches people through the API
 * proxy as filters change.
 */
export default function PeoplePage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-3">
          <p className="eyebrow enter-rise">People</p>
          <h1 className="text-3xl text-fg">Everyone at the company</h1>
        </div>
        <PeopleViewsNav current="/app/people" />
      </header>
      <PeopleDirectory />
    </div>
  );
}
