import Link from "next/link";

import { Button } from "@/components/ui/button";
import type { Problem } from "@/lib/problem";

import { ProblemView } from "./problem-view";
import { RetryButton } from "./retry-button";

/**
 * A page section whose data could not be loaded, with the way out that fits
 * the failure: sign in again after a 401, go back for a 403 or 404, and try
 * again for everything else.
 */
export function PageProblem({ problem, headingLevel = "h2" }: { problem: Problem; headingLevel?: "h1" | "h2" }) {
  let actions;
  if (problem.status === 401) {
    actions = (
      <Button asChild>
        <Link href="/login?reason=expired">Sign in again</Link>
      </Button>
    );
  } else if (problem.status === 403 || problem.status === 404) {
    actions = (
      <Button asChild variant="secondary">
        <Link href="/app">Back to the Command Center</Link>
      </Button>
    );
  } else {
    actions = (
      <>
        <RetryButton />
        <Button asChild variant="secondary">
          <Link href="/status">Check system status</Link>
        </Button>
      </>
    );
  }
  return <ProblemView problem={problem} headingLevel={headingLevel} actions={actions} className="py-6" />;
}
