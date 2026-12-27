import { Suspense } from "react";
import type { Metadata } from "next";

import { AiConnections } from "@/components/settings/ai-connections";
import { AiConnectionsSkeleton } from "@/components/settings/ai-connections-skeleton";

export const metadata: Metadata = {
  title: "AI connections",
};

/**
 * Settings → AI connections: personal access tokens for an editor's AI
 * agent, how to connect it, and what it has done. The heading is part of the
 * prerendered page; the tokens and the connection stream in from the server.
 */
export default function AiConnectionsPage() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Settings</p>
        <h1 className="text-3xl text-fg">AI connections</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Connect an editor&apos;s AI agent to Verve. It acts as you, within the scopes you choose, and every change waits for your confirmation.
        </p>
      </header>
      <Suspense fallback={<AiConnectionsSkeleton />}>
        <AiConnections />
      </Suspense>
    </div>
  );
}
