"use client";

import { useEffect } from "react";
import Link from "next/link";

import { ProblemView } from "@/components/feedback/problem-view";
import { Button } from "@/components/ui/button";
import { BrandLink } from "@/components/verve/brand-link";
import { toDisplayProblem } from "@/lib/problem";

/** The last line of defence: a page-level failure anywhere outside the app shell. */
export default function RootError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto flex min-h-dvh max-w-3xl flex-col gap-16 px-6 py-6">
      <header>
        <BrandLink />
      </header>
      <main id="main" tabIndex={-1} className="outline-none">
        <ProblemView
          problem={toDisplayProblem(error)}
          actions={
            <>
              <Button onClick={retry}>Try again</Button>
              <Button asChild variant="secondary">
                <Link href="/">Back to home</Link>
              </Button>
            </>
          }
        />
      </main>
    </div>
  );
}
