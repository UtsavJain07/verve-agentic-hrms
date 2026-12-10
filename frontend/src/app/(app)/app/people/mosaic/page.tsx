import { Suspense } from "react";
import type { Metadata } from "next";

import { MosaicSkeleton } from "@/components/people/mosaic/mosaic-skeleton";
import { PeopleMosaic } from "@/components/people/mosaic/people-mosaic";
import { PeopleViewsNav } from "@/components/people/people-views-nav";

export const metadata: Metadata = {
  title: "People mosaic",
};

/**
 * The company as a mosaic. The heading is part of the prerendered page; the
 * wall streams in from the server once the API has answered.
 */
export default function PeopleMosaicPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-3">
          <p className="eyebrow enter-rise">People</p>
          <h1 className="text-3xl text-fg">Every person, one piece of the whole</h1>
        </div>
        <PeopleViewsNav current="/app/people/mosaic" />
      </header>
      <Suspense fallback={<MosaicSkeleton />}>
        <PeopleMosaic />
      </Suspense>
    </div>
  );
}
