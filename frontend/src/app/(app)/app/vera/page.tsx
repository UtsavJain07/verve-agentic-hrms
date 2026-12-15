import type { Metadata } from "next";

import { VeraLoader } from "./vera-loader";

export const metadata: Metadata = {
  title: "Vera",
};

/**
 * Vera's own page, everyone's: the conversations, the one on screen and its
 * message box. The heading is part of the prerendered page; the rest runs in
 * the browser.
 */
export default function VeraPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">AI copilot</p>
        <h1 className="text-3xl text-fg">Vera</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Ask about your team, leave, pay and policies. Vera proposes, explains its reasons and waits for your approval before anything changes.
        </p>
      </header>
      <VeraLoader />
    </div>
  );
}
