import type { ReactNode } from "react";

import { ToasterHost } from "@/components/feedback/toaster-host";
import { Copyright } from "@/components/verve/copyright";
import { RELEASE_NAME } from "@/lib/app-version";

import { BottomNav } from "./bottom-nav";
import { Sidebar } from "./sidebar";
import { Topbar } from "./topbar";

/**
 * The frame around every app page: a sidebar on wide screens, a bottom
 * navigation bar on narrow ones, and the topbar above the content. On paper
 * only the page itself shows: the frame around it is screen-only.
 */
export function AppShell({ version, children }: { version: string; children: ReactNode }) {
  return (
    <div className="min-h-dvh md:grid md:grid-cols-[16.5rem_minmax(0,1fr)] print:block">
      <aside className="hidden md:block print:hidden">
        <Sidebar version={version} release={RELEASE_NAME} />
      </aside>
      <div className="flex min-w-0 flex-col">
        <Topbar />
        {/* The skip link targets this; tabIndex lets it take focus without a visible ring. At least
            the viewport's height under the 4rem topbar, so the footer starts below the fold and
            never moves in view while a page loads. */}
        <main
          id="main"
          tabIndex={-1}
          className="min-h-[calc(100dvh-4rem)] flex-1 px-4 pt-8 pb-14 outline-none sm:px-6 lg:px-10 print:min-h-0"
        >
          {children}
        </main>
        {/* The bottom padding on narrow screens keeps the notice clear of the bottom navigation. */}
        <footer className="border-t border-grout px-4 pt-5 pb-28 sm:px-6 md:pb-5 lg:px-10 print:hidden">
          <Copyright />
        </footer>
      </div>
      <BottomNav />
      <ToasterHost />
    </div>
  );
}
