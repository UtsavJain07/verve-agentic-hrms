import Link from "next/link";
import { ArrowRight } from "lucide-react";

import type { CareerJobView } from "@/lib/careers/types";

import { JobFacts } from "./job-facts";

/**
 * An open job as a glazed card: its title, facts and summary. The title is
 * the card's one link, stretched over the whole card so the card is one big
 * target. Rendered on the server with CSS only, so the list costs no script.
 */
export function JobCard({ job }: { job: CareerJobView }) {
  const headingId = `job-${job.id}`;
  return (
    <article
      aria-labelledby={headingId}
      className="glaze group/job relative flex h-full flex-col gap-4 overflow-hidden rounded-card p-5 [--tile-accent:var(--terracotta)] sm:p-6"
      data-testid="job-card"
    >
      <span aria-hidden className="tile-edge pointer-events-none absolute inset-x-6 top-0 h-px opacity-0 transition-opacity duration-ui group-hover/job:opacity-80" />
      <h2 id={headingId} className="text-xl text-fg">
        <Link
          href={`/careers/${job.id}`}
          className="rounded-tile after:absolute after:inset-0 after:rounded-card group-hover/job:text-terracotta"
        >
          {job.title}
        </Link>
      </h2>
      <JobFacts job={job} />
      {job.summary && <p className="line-clamp-3 text-md text-fg-muted">{job.summary}</p>}
      <p aria-hidden className="mt-auto inline-flex items-center gap-1.5 pt-1 text-md font-medium text-fg">
        Read more and apply
        <ArrowRight className="size-4 transition-transform duration-ui group-hover/job:translate-x-0.5 motion-reduce:transition-none" />
      </p>
    </article>
  );
}
