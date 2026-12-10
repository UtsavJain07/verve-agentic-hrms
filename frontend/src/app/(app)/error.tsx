"use client";

import { useEffect } from "react";
import Link from "next/link";

import { ProblemView } from "@/components/feedback/problem-view";
import { Button } from "@/components/ui/button";
import { toDisplayProblem } from "@/lib/problem";

/** Catches failures inside an app page while keeping the shell (and its navigation) in place. */
export default function AppError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <ProblemView
      className="mx-auto max-w-3xl py-10"
      problem={toDisplayProblem(error)}
      actions={
        <>
          <Button onClick={retry}>Try again</Button>
          <Button asChild variant="secondary">
            <Link href="/status">Check system status</Link>
          </Button>
        </>
      }
    />
  );
}
