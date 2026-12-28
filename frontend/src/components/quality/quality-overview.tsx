import type { ReactNode } from "react";

import { PageProblem } from "@/components/feedback/page-problem";
import { Skeleton } from "@/components/ui/skeleton";
import type { Settled } from "@/lib/api/request";
import { load, pageApi } from "@/lib/server/page-api";

import { FairnessPanel } from "./fairness-panel";
import { GuardrailPanel, LATEST_EVENTS } from "./guardrail-panel";
import { JudgeAgreement } from "./judge-agreement";
import { JudgeCard } from "./judge-card";
import { RedteamMatrix } from "./redteam-matrix";
import { Section } from "./section";
import { SuiteCard } from "./suite-card";
import { TrendsSection } from "./trends-section";

/** A section whose data the API would not give: its heading stays, with the reason. */
function Unavailable({ id, title, result, children }: { id: string; title: string; result: Settled<unknown>; children: ReactNode }) {
  if (result.ok) {
    return children;
  }
  return (
    <Section id={id} title={title}>
      <p className="text-md text-fg-muted">This part could not be read: {result.problem.title}.</p>
    </Section>
  );
}

/**
 * The Quality page's content, read on the server as the viewer and rendered
 * there: the six suites' latest runs and the judge card, then the trends,
 * the red-team matrix, fairness, the judge's agreement and the guardrails.
 * Only the two charts load code in the browser, after the page.
 */
export async function QualityOverview() {
  const api = await pageApi();
  const [overview, redteam, fairness, events] = await Promise.all([
    load(api.GET("/admin/quality/overview")),
    load(api.GET("/admin/quality/redteam")),
    load(api.GET("/admin/quality/fairness")),
    load(api.GET("/admin/guardrail-events", { params: { query: { limit: LATEST_EVENTS } } })),
  ]);
  if (!overview.ok) {
    return <PageProblem problem={overview.problem} />;
  }
  const { suites, judge, guardrails } = overview.data;

  return (
    <div className="flex flex-col gap-14" data-testid="quality-overview">
      <Section id="suites" title="Latest runs" description="Each suite's latest complete run: live runs first, then replays.">
        <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
          {suites.map((card, index) => (
            <SuiteCard key={card.suite} card={card} order={index} />
          ))}
          <JudgeCard judge={judge} order={suites.length} />
        </div>
      </Section>
      <TrendsSection suites={suites} />
      <Unavailable id="redteam" title="Red-team matrix" result={redteam}>
        {redteam.ok && <RedteamMatrix matrix={redteam.data} />}
      </Unavailable>
      <Unavailable id="fairness" title="Fairness" result={fairness}>
        {fairness.ok && <FairnessPanel fairness={fairness.data} />}
      </Unavailable>
      <JudgeAgreement judge={judge} />
      <GuardrailPanel summary={guardrails} events={events} />
    </div>
  );
}

/** The page's outline while the server reads it. */
export function QualitySkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the latest evaluation runs</span>
      <Skeleton className="h-7 w-40" />
      <div className="grid gap-grout md:grid-cols-2 xl:grid-cols-3">
        {Array.from({ length: 7 }, (_, index) => (
          <Skeleton key={index} className="h-72 rounded-card" />
        ))}
      </div>
      <Skeleton className="h-80 rounded-card" />
    </div>
  );
}
