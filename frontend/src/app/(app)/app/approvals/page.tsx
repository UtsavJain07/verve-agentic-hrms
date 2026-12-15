import type { Metadata } from "next";

import { ApprovalsLoader } from "@/components/approvals/approvals-loader";

export const metadata: Metadata = {
  title: "Approvals",
};

/**
 * The approvals inbox, for everyone signed in: people who decide find their
 * team's requests here, and everyone finds what Vera proposed for them. The
 * heading is part of the prerendered page; the inbox runs in the browser.
 */
export default function ApprovalsPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Time and leave</p>
        <h1 className="text-3xl text-fg">Approvals</h1>
        <p className="max-w-prose text-md text-fg-muted">Requests waiting for your decision, oldest first, with what each would mean for the team.</p>
      </header>
      <ApprovalsLoader />
    </div>
  );
}
