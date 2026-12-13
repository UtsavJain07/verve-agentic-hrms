import type { EmploymentType } from "@/lib/api/types";

import type { CareerJobDetailView, CareerJobPageView, CareerJobView, CareersListView } from "./types";

/*
 * From the careers API's answers to the pages' views. Each "source" below
 * lists exactly the fields a view reads, named as the API names them; the
 * generated schema types fit them as long as those fields exist.
 */

export interface CareerJobSource {
  id: string;
  title: string;
  department: string;
  location: string;
  employment_type: EmploymentType;
  posted_on: string;
  summary: string;
}

export interface CareersPageSource {
  company: string;
  sandbox: boolean;
  jobs: CareerJobSource[];
}

export interface CareerJobDetailSource extends CareerJobSource {
  company: string;
  sandbox: boolean;
  description_md: string;
}

/** How a job's kind of employment reads to someone applying for it. */
export const EMPLOYMENT_TYPE: Record<EmploymentType, string> = {
  full_time: "Full time",
  part_time: "Part time",
  contract: "Contract",
  intern: "Internship",
};

export function toCareerJobView(source: CareerJobSource): CareerJobView {
  return {
    id: source.id,
    title: source.title,
    department: source.department,
    location: source.location,
    employmentType: source.employment_type,
    postedOn: source.posted_on,
    summary: source.summary.trim(),
  };
}

export function toCareersListView(source: CareersPageSource): CareersListView {
  return { company: source.company, sandbox: source.sandbox, jobs: source.jobs.map(toCareerJobView) };
}

export function toCareerJobPageView(source: CareerJobDetailSource): CareerJobPageView {
  const job: CareerJobDetailView = { ...toCareerJobView(source), descriptionMd: source.description_md };
  return { company: source.company, sandbox: source.sandbox, job };
}

/** "3 open jobs", "1 open job", "No open jobs". */
export function openJobsCount(count: number): string {
  if (count === 0) {
    return "No open jobs";
  }
  return `${count} open ${count === 1 ? "job" : "jobs"}`;
}
