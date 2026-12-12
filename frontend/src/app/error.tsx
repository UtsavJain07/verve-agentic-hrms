"use client";

import { useEffect } from "react";

import { ProblemView } from "@/components/feedback/problem-view";
import { Button } from "@/components/ui/button";
import { BRAND_LINK_CLASS, BrandMark } from "@/components/verve/brand-mark";
import { toDisplayProblem } from "@/lib/problem";

/**
 * The last line of defence: a page-level failure anywhere outside the app shell.
 *
 * Its links are plain links on purpose: after a failure a full page load starts
 * the app afresh, and every page loads this boundary, so it keeps the router's
 * link code out of its own bundle (the shell already ships it once).
 */
export default function RootError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto flex min-h-dvh max-w-3xl flex-col gap-16 px-6 py-6">
      <header>
        <a href="/" className={BRAND_LINK_CLASS}>
          <BrandMark />
        </a>
      </header>
      <main id="main" tabIndex={-1} className="outline-none">
        <ProblemView
          problem={toDisplayProblem(error)}
          actions={
            <>
              <Button onClick={retry}>Try again</Button>
              <Button asChild variant="secondary">
                <a href="/">Back to home</a>
              </Button>
            </>
          }
        />
      </main>
    </div>
  );
}
