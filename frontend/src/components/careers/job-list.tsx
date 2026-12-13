import { BriefcaseBusiness } from "lucide-react";

import type { CareerJobView } from "@/lib/careers/types";

import { JobCard } from "./job-card";

/** The open jobs as cards, two across on wider screens, or a word on what to expect when there are none. */
export function JobList({ jobs }: { jobs: readonly CareerJobView[] }) {
  if (jobs.length === 0) {
    return (
      <div className="flex items-start gap-3 rounded-card border border-dashed border-grout-strong px-5 py-6 text-md text-fg-muted">
        <BriefcaseBusiness aria-hidden className="mt-0.5 size-4 shrink-0" />
        <p>No jobs are open right now. New ones appear here as soon as they open.</p>
      </div>
    );
  }
  return (
    <ul aria-label="Open jobs" className="grid gap-grout md:grid-cols-2">
      {jobs.map((job, index) => (
        <li key={job.id} className="enter-tile" style={{ "--stagger": Math.min(index, 11) }}>
          <JobCard job={job} />
        </li>
      ))}
    </ul>
  );
}
