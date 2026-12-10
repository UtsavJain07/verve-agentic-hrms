import type { Metadata } from "next";

import { StatusBoardView } from "@/components/status/status-board-view";
import { APP_VERSION } from "@/lib/app-version";

export const metadata: Metadata = {
  title: "System status",
  description: "Live health of this Verve deployment: the web app, API, database, migrations and Redis.",
};

/**
 * The public status page. The heading is prerendered; the live board loads
 * in the browser behind a skeleton, then polls the API every 10 seconds.
 */
export default function StatusPage() {
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-10 px-4 pt-10 pb-24 sm:px-6 md:pt-14">
      <header className="flex flex-col gap-3">
        <p className="eyebrow">Live checks</p>
        <h1 className="text-3xl text-fg sm:text-4xl">System status</h1>
        <p className="max-w-2xl text-lg text-fg-muted">
          Every part of this Verve deployment, as the API reports it right now.
        </p>
      </header>
      <StatusBoardView webVersion={APP_VERSION} />
    </div>
  );
}
