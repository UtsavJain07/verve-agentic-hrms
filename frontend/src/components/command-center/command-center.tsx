import { PageProblem } from "@/components/feedback/page-problem";
import { toPostView } from "@/lib/announcements/mappers";
import type { PostView } from "@/lib/announcements/types";
import type { Settled } from "@/lib/api/request";
import { formatDate } from "@/lib/people/dates";
import { firstNameOf } from "@/lib/people/names";
import { load, pageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";

import { AnnouncementsTile } from "./announcements-tile";
import { DepartmentBars } from "./department-bars";
import { JoinersStrip } from "./joiners-strip";
import { KpiRow } from "./kpi-row";
import { LocationSplit } from "./location-split";
import { PinnedCharts } from "./pinned-charts";
import { QuickActions } from "./quick-actions";
import { TimeAndLeave, loadTimeAndLeave } from "./time-and-leave";

/** The tile shows the pinned post and the latest two, so the feed's first three are all it needs. */
const TILE_POSTS = 3;

/**
 * The Command Center's live part, rendered on the server per request: the
 * company's numbers, the viewer's day (who is out, what waits for them,
 * their leave) and the latest announcements, read in parallel, and the
 * viewer from the session cookie. The browser receives finished HTML and
 * downloads no code for any of it.
 */
export async function CommandCenter() {
  const [viewer, api] = await Promise.all([getViewer(), pageApi()]);
  // All start at once, so the day's figures and the announcements add no wait of their own.
  const [result, today, feed, meta] = await Promise.all([
    load(api.GET("/dashboard/summary")),
    viewer ? loadTimeAndLeave(api, viewer) : null,
    load(api.GET("/announcements", { params: { query: { limit: TILE_POSTS } } })),
    load(api.GET("/meta")),
  ]);
  if (!result.ok) {
    return <PageProblem problem={result.problem} />;
  }
  const posts: Settled<PostView[]> = feed.ok ? { ok: true, data: feed.data.items.map((post) => toPostView(post)) } : feed;
  const summary = result.data;
  const greeting = viewer?.employee ? `Welcome back, ${firstNameOf(viewer.employee.name)}.` : "Welcome back.";

  return (
    <>
      <p className="enter-rise -mt-6 text-lg text-fg-muted" style={{ "--stagger": 1 }}>
        {greeting} Here is the company as of {formatDate(summary.as_of)}.
      </p>
      <KpiRow summary={summary} />
      {today && <TimeAndLeave data={today} />}
      <div className="enter-tile" style={{ "--stagger": 4 }}>
        <AnnouncementsTile result={posts} timeZone={meta.ok ? meta.data.clock.timezone : undefined} />
      </div>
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
      {viewer && <PinnedCharts viewer={viewer} api={api} />}
    </>
  );
}
