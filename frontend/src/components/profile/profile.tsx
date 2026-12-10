import { Suspense } from "react";

import { PageProblem } from "@/components/feedback/page-problem";
import type { Employee } from "@/lib/api/types";
import { PROFILE_TABS, parseProfileTab, type ProfileTab } from "@/lib/people/profile-tabs";
import type { Problem } from "@/lib/problem";
import { load, pageApi, type PageApi } from "@/lib/server/page-api";
import { getViewer } from "@/lib/server/viewer";
import type { Viewer } from "@/lib/session/viewer";

import { JobPayPanel } from "./job-pay-panel";
import { OverviewPanel } from "./overview-panel";
import { PrivatePanel } from "./private-panel";
import { ProfileHeader } from "./profile-header";
import { PanelSkeleton } from "./profile-skeleton";
import { ProfileTabsNav } from "./profile-tabs-nav";
import { TimelinePanel } from "./timeline-panel";

type Params = Promise<{ id: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/** People's ids are UUIDs; anything else cannot be anyone, so the API is not even asked. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const NO_SUCH_PERSON: Problem = {
  type: "urn:verve:problem:not-found",
  title: "There is no one here",
  status: 404,
  detail: "This link does not lead to anyone at the company. Check that it was copied in full.",
};

interface PanelProps {
  tab: ProfileTab;
  employee: Employee;
  viewer: Viewer | null;
  api: PageApi;
  cursor: string | null;
}

/** The section the URL asks for. Each loads its own data, so only the open one costs a request. */
function Panel({ tab, employee, viewer, api, cursor }: PanelProps) {
  switch (tab) {
    case "job":
      return <JobPayPanel employee={employee} viewer={viewer} api={api} />;
    case "private":
      return <PrivatePanel employee={employee} viewer={viewer} api={api} />;
    case "timeline":
      return <TimelinePanel employee={employee} api={api} cursor={cursor} />;
    default:
      return <OverviewPanel employee={employee} api={api} />;
  }
}

/**
 * A person's profile, rendered on the server per request: the header, the
 * section links and the open section. Switching sections loads only that
 * section; the header stays as it is.
 */
export async function Profile({ params, searchParams }: { params: Params; searchParams: SearchParams }) {
  const [{ id }, query] = await Promise.all([params, searchParams]);
  if (!UUID.test(id)) {
    return <PageProblem problem={NO_SUCH_PERSON} headingLevel="h1" />;
  }
  const [viewer, api] = await Promise.all([getViewer(), pageApi()]);
  const result = await load(api.GET("/people/{employee_id}", { params: { path: { employee_id: id } } }));
  if (!result.ok) {
    return <PageProblem problem={result.problem} headingLevel="h1" />;
  }
  const employee = result.data;
  const tab = parseProfileTab(query.tab);
  const cursor = typeof query.cursor === "string" && query.cursor !== "" ? query.cursor : null;
  const label = PROFILE_TABS.find((candidate) => candidate.id === tab)?.label ?? "Overview";

  return (
    <>
      <ProfileHeader employee={employee} viewer={viewer} />
      <div className="flex flex-col gap-6">
        <ProfileTabsNav employeeId={employee.id} current={tab} />
        <section aria-labelledby="profile-section-heading" className="flex flex-col">
          <h2 id="profile-section-heading" className="sr-only">
            {label}
          </h2>
          {/* A new key per section and page shows the skeleton again instead of the old section. */}
          <Suspense key={`${tab}:${cursor ?? ""}`} fallback={<PanelSkeleton />}>
            <Panel tab={tab} employee={employee} viewer={viewer} api={api} cursor={cursor} />
          </Suspense>
        </section>
      </div>
    </>
  );
}
