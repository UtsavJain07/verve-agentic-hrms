import { Suspense } from "react";
import type { Metadata } from "next";

import { PermissionGate } from "@/components/admin/permission-gate";
import { AskLoader } from "@/components/analytics/ask-loader";
import { Dashboards, DashboardsSkeleton } from "@/components/analytics/dashboards";
import { PinFocus } from "@/components/analytics/pin-focus";

export const metadata: Metadata = {
  title: "Analytics",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * Analytics, for managers, HR and admins: a pinned chart when one is opened
 * from the Command Center, Ask your data, and the prebuilt dashboards. The
 * heading is part of the prerendered page; the dashboards stream in as
 * finished SVG from the server, and the question box loads in the browser
 * once the page has (straight in the page, so it starts without waiting for
 * the server's sections).
 */
export default function AnalyticsPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-10">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Insight</p>
        <h1 className="text-3xl text-fg">Analytics</h1>
        <p className="max-w-prose text-md text-fg-muted">
          The organisation in numbers, run fresh for you on every visit: a manager sees their team, HR and admins see everyone.
        </p>
      </header>
      <Suspense fallback={null}>
        <PinFocus searchParams={searchParams} />
      </Suspense>
      <AskLoader />
      <Suspense fallback={<DashboardsSkeleton />}>
        <PermissionGate permission="analytics.query" refusal="Analytics is for managers, HR and admins.">
          <Dashboards />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
