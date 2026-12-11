import { PageProblem } from "@/components/feedback/page-problem";
import { formatDate } from "@/lib/people/dates";
import { firstNameOf } from "@/lib/people/names";
import { load, pageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";

import { DepartmentBars } from "./department-bars";
import { JoinersStrip } from "./joiners-strip";
import { KpiRow } from "./kpi-row";
import { LocationSplit } from "./location-split";
import { QuickActions } from "./quick-actions";
import { TimeAndLeave, loadTimeAndLeave } from "./time-and-leave";

/**
 * The Command Center's live part, rendered on the server per request: the
 * company's numbers and the viewer's day (who is out, what waits for them,
 * their leave), read in parallel, and the viewer from the session cookie.
 * The browser receives finished HTML and downloads no code for any of it.
 */
export async function CommandCenter() {
  const [viewer, api] = await Promise.all([getViewer(), pageApi()]);
  // Both start at once, so the day's figures add no wait of their own.
  const [result, today] = await Promise.all([load(api.GET("/dashboard/summary")), viewer ? loadTimeAndLeave(api, viewer) : null]);
  if (!result.ok) {
    return <PageProblem problem={result.problem} />;
  }
  const summary = result.data;
  const greeting = viewer?.employee ? `Welcome back, ${firstNameOf(viewer.employee.name)}.` : "Welcome back.";

  return (
    <>
      <p className="enter-rise -mt-6 text-lg text-fg-muted" style={{ "--stagger": 1 }}>
        {greeting} Here is the company as of {formatDate(summary.as_of)}.
      </p>
      <KpiRow summary={summary} />
      {today && <TimeAndLeave data={today} />}
      <div className="grid gap-grout lg:grid-cols-5">
        <div className="enter-tile lg:col-span-3" style={{ "--stagger": 4 }}>
          <DepartmentBars rows={summary.by_department} headcount={summary.headcount} />
        </div>
        <div className="enter-tile lg:col-span-2" style={{ "--stagger": 5 }}>
          <LocationSplit rows={summary.by_location} />
        </div>
      </div>
      <JoinersStrip joiners={summary.joiners_last_30_days} asOf={summary.as_of} />
      {viewer && <QuickActions viewer={viewer} />}
    </>
  );
}
