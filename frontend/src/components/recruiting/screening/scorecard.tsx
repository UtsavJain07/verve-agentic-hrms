import { PageProblem } from "@/components/feedback/page-problem";
import type { Problem } from "@/lib/problem";
import { load, pageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";
import { roleRefusal } from "@/lib/session/refusal";
import { can } from "@/lib/session/viewer";

import { ScorecardView } from "./scorecard-view";

type Params = Promise<{ id: string }>;

/** Screenings' ids are UUIDs; anything else cannot be one, so the API is not even asked. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const NO_SUCH_SCORECARD: Problem = {
  type: "urn:verve:problem:not-found",
  title: "There is no scorecard here",
  status: 404,
  detail: "This link does not lead to a screening you can see. Check that it was copied in full.",
};

/**
 * A scorecard, read on the server per request. Interview panelists never
 * see AI screenings, so scores cannot sway their interviews: only HR, admins
 * and the job's hiring manager get past the role check (and the API checks
 * the job too).
 */
export async function Scorecard({ params }: { params: Params }) {
  const { id } = await params;
  if (!UUID.test(id)) {
    return <PageProblem problem={NO_SUCH_SCORECARD} headingLevel="h1" />;
  }
  const [viewer, api] = await Promise.all([getViewer(), pageApi()]);
  if (viewer !== null && !can(viewer, "recruiting.read")) {
    return <PageProblem problem={roleRefusal("AI scorecards are for HR, admins and the job's hiring manager.")} headingLevel="h1" />;
  }
  const result = await load(api.GET("/recruiting/screenings/{screening_id}", { params: { path: { screening_id: id } } }));
  if (!result.ok) {
    return <PageProblem problem={result.problem} headingLevel="h1" />;
  }
  return <ScorecardView screening={result.data} />;
}
