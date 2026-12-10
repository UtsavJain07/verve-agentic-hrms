import type { Metadata } from "next";

import { ArrivingNext } from "@/components/overview/arriving-next";
import { ReleaseSummary } from "@/components/overview/release-summary";
import { CompactHealthView } from "@/components/status/compact-health-view";

export const metadata: Metadata = {
  title: "Overview",
};

/** The workspace home: what this release holds, live health, and what comes next. */
export default function OverviewPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-12">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Overview</p>
        <h1 className="text-3xl text-fg">Welcome to Verve</h1>
        <p className="enter-rise max-w-2xl text-lg text-fg-muted" style={{ "--stagger": 1 }}>
          This is the Foundations release: the base every part of Verve is built on. Each release lays the next
          piece.
        </p>
      </header>

      <div className="grid gap-grout lg:grid-cols-3">
        <div className="enter-tile lg:col-span-2">
          <ReleaseSummary />
        </div>
        <div className="enter-tile" style={{ "--stagger": 1 }}>
          <CompactHealthView />
        </div>
      </div>

      <ArrivingNext firstStagger={2} />
    </div>
  );
}
