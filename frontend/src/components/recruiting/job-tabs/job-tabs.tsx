import Link from "next/link";

import { cn } from "@/lib/utils";

/** A job's pages: its board, its AI screening, the rubric screening uses, and the fairness audit. */
export const JOB_TABS = [
  { id: "pipeline", label: "Pipeline", path: "" },
  { id: "screening", label: "Screening", path: "/screening" },
  { id: "rubric", label: "Rubric", path: "/rubric" },
  { id: "fairness", label: "Fairness", path: "/fairness" },
] as const;

export type JobTab = (typeof JOB_TABS)[number]["id"];

/** The link to `tab` of the job `jobId`. */
export function jobTabHref(jobId: string, tab: JobTab): string {
  const path = JOB_TABS.find((candidate) => candidate.id === tab)?.path ?? "";
  return `/app/recruiting/jobs/${encodeURIComponent(jobId)}${path}`;
}

interface JobTabsProps {
  jobId: string;
  current: JobTab;
  /** Whether the viewer may run fairness audits (HR and admins); others do not see the tab. */
  canAudit: boolean;
}

/**
 * A job's pages as links styled as tabs, each its own URL; the current one is
 * marked for screen readers with aria-current.
 */
export function JobTabs({ jobId, current, canAudit }: JobTabsProps) {
  const tabs = JOB_TABS.filter((tab) => tab.id !== "fairness" || canAudit || current === "fairness");
  return (
    <nav aria-label="Job pages" className="-mb-px overflow-x-auto border-b border-grout" data-testid="job-tabs">
      <ul className="flex gap-1">
        {tabs.map((tab) => {
          const active = tab.id === current;
          return (
            <li key={tab.id}>
              <Link
                href={jobTabHref(jobId, tab.id)}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative flex h-11 items-center px-4 text-md whitespace-nowrap text-fg-muted transition-colors duration-hover hover:text-fg",
                  active && "text-fg after:absolute after:inset-x-3 after:-bottom-px after:h-0.5 after:rounded-full after:bg-terracotta",
                )}
              >
                {tab.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** The tabs' place while the page's address is read: the same height, so nothing below moves. */
export function JobTabsSkeleton() {
  return <div aria-hidden className="h-11 border-b border-grout" />;
}
