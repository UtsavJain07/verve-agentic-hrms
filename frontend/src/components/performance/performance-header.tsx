import { Suspense } from "react";

import { calibrates } from "@/lib/performance/access";
import { getViewer } from "@/lib/server/viewer";

import { PerformanceTabs, type PerformanceTab } from "./performance-tabs";

/** The tabs as they are for the viewer: the 9-box only for the people who calibrate. */
async function ViewerTabs({ current }: { current: PerformanceTab }) {
  const viewer = await getViewer();
  return <PerformanceTabs current={current} showNineBox={viewer !== null && calibrates(viewer)} />;
}

interface PerformanceHeaderProps {
  current: PerformanceTab;
  title: string;
  description: string;
}

/**
 * The heading of each performance page, then its tabs. The heading is part
 * of the prerendered page; the tabs wait for the session cookie, showing the
 * tabs everyone has until then.
 */
export function PerformanceHeader({ current, title, description }: PerformanceHeaderProps) {
  return (
    <header className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Performance</p>
        <h1 className="text-3xl text-fg">{title}</h1>
        <p className="max-w-prose text-md text-fg-muted">{description}</p>
      </div>
      <Suspense fallback={<PerformanceTabs current={current} showNineBox={false} />}>
        <ViewerTabs current={current} />
      </Suspense>
    </header>
  );
}
