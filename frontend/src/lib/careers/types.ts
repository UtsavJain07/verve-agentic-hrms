import type { EmploymentType } from "@/lib/api/types";

/*
 * The careers pages' own view of open jobs. Components take these small
 * shapes as props; lib/careers/jobs.ts builds them from the API's answers, so
 * the components never depend on how the API happens to name a field.
 */

/** An open job as the careers list shows it. Nothing internal: no hiring manager, grade or counts. */
export interface CareerJobView {
  id: string;
  title: string;
  department: string;
  /** The office, by name. */
  location: string;
  employmentType: EmploymentType;
  /** "YYYY-MM-DD": the day the job opened. */
  postedOn: string;
  /** The description's first paragraph as plain text, at most 200 characters. */
  summary: string;
}

/** An open job with its whole description, for its own page. */
export interface CareerJobDetailView extends CareerJobView {
  /** Markdown, rendered on the server. */
  descriptionMd: string;
}

/** What every careers page knows about the company behind it. */
export interface CareersSite {
  /** The company that is hiring. */
  company: string;
  /** True while applications are kept in a sandbox, as in the demo: the pages say so. */
  sandbox: boolean;
}

/** The careers list: the company, whether it is a sandbox, and its open jobs, newest first. */
export interface CareersListView extends CareersSite {
  jobs: CareerJobView[];
}

/** A job's page: the company, whether it is a sandbox, and the job. */
export interface CareerJobPageView extends CareersSite {
  job: CareerJobDetailView;
}
