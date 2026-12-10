import type { Metadata } from "next";

import { OrgChart } from "@/components/org/org-chart";

export const metadata: Metadata = {
  title: "Org chart",
};

/**
 * The org chart. The heading is part of the prerendered page; the chart is
 * drawn in the browser from the API's tree, one card per person.
 */
export default function OrgPage() {
  return (
    <div className="mx-auto flex max-w-[96rem] flex-col gap-6">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Org chart</p>
        <h1 className="text-3xl text-fg">Who reports to whom</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Drag to move around, scroll or pinch to zoom, and search to fly straight to someone. Teams open and close from
          each manager&apos;s card.
        </p>
      </header>
      <OrgChart />
    </div>
  );
}
