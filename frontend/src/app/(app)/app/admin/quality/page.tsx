import { Suspense } from "react";
import type { Metadata } from "next";

import { PermissionGate } from "@/components/admin/permission-gate";
import { QualityOverview, QualitySkeleton } from "@/components/quality/quality-overview";

export const metadata: Metadata = {
  title: "Quality",
};

/**
 * Quality, for the people who look after the AI features. The heading is
 * part of the prerendered page; the latest evaluation runs stream in from
 * the server, and only the charts load code in the browser, after the page.
 */
export default function QualityPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-10">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Admin</p>
        <h1 className="text-3xl text-fg">Quality</h1>
        <p className="max-w-prose text-md text-fg-muted">How Verve&apos;s AI features measure up in their latest evaluation runs.</p>
      </header>
      <Suspense fallback={<QualitySkeleton />}>
        <PermissionGate permission="ai.quality.read" refusal="Quality is for the people who look after the AI features.">
          <QualityOverview />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
