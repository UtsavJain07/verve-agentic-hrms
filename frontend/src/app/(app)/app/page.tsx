import { Suspense } from "react";
import type { Metadata } from "next";

import { CommandCenter } from "@/components/command-center/command-center";
import { CommandCenterSkeleton } from "@/components/command-center/command-center-skeleton";

export const metadata: Metadata = {
  title: "Command Center",
};

/**
 * The workspace home. The heading is part of the prerendered page; the
 * numbers stream in from the server as soon as the API has answered.
 */
export default function CommandCenterPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Command Center</p>
        <h1 className="text-3xl text-fg">Your organisation at a glance</h1>
      </header>
      <Suspense fallback={<CommandCenterSkeleton />}>
        <CommandCenter />
      </Suspense>
    </div>
  );
}
