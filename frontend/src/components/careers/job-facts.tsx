import type { ReactNode } from "react";
import { BriefcaseBusiness, Building2, CalendarDays, MapPin, type LucideIcon } from "lucide-react";

import { EMPLOYMENT_TYPE } from "@/lib/careers/jobs";
import type { CareerJobView } from "@/lib/careers/types";
import { formatDate } from "@/lib/people/dates";
import { cn } from "@/lib/utils";

function Fact({ term, icon: Icon, children }: { term: string; icon: LucideIcon; children: ReactNode }) {
  return (
    <div className="flex items-center gap-1.5">
      {/* The icon stands for the term on screen; screen readers hear the term itself. */}
      <dt className="sr-only">{term}</dt>
      <Icon aria-hidden className="size-4 shrink-0" strokeWidth={1.75} />
      <dd>{children}</dd>
    </div>
  );
}

/** A job's department, office, kind of employment and the day it was posted, on one line that wraps. */
export function JobFacts({ job, className }: { job: CareerJobView; className?: string }) {
  return (
    <dl className={cn("flex flex-wrap gap-x-5 gap-y-1.5 text-sm text-fg-muted", className)}>
      <Fact term="Department" icon={Building2}>
        {job.department}
      </Fact>
      <Fact term="Office" icon={MapPin}>
        {job.location}
      </Fact>
      <Fact term="Employment" icon={BriefcaseBusiness}>
        {EMPLOYMENT_TYPE[job.employmentType]}
      </Fact>
      <Fact term="Posted" icon={CalendarDays}>
        Posted <time dateTime={job.postedOn}>{formatDate(job.postedOn)}</time>
      </Fact>
    </dl>
  );
}
