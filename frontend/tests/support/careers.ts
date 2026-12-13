import type { CareerJob, CareerJobDetail, CareersPage } from "@/lib/api/types";
import type { ApplyValues } from "@/lib/careers/apply";

/*
 * Fixtures for the careers tests, shaped like the API's answers. The company,
 * its jobs and everyone applying are made up, with example.com addresses.
 */

export const JOB_ID = "0193a7c2-0000-7000-8000-00000000a001";
export const DESIGN_JOB_ID = "0193a7c2-0000-7000-8000-00000000a002";

export function careerJobSource(id = JOB_ID, overrides: Partial<CareerJob> = {}): CareerJob {
  return {
    id,
    title: "Senior Backend Engineer",
    department: "Engineering",
    location: "Bengaluru HQ",
    employment_type: "full_time",
    posted_on: "2026-12-01",
    summary: "Build the services behind payroll and hiring, in Python and Postgres.",
    ...overrides,
  };
}

export function careersPageSource(overrides: Partial<CareersPage> = {}): CareersPage {
  return {
    company: "Azulejo Labs",
    sandbox: true,
    jobs: [
      careerJobSource(),
      careerJobSource(DESIGN_JOB_ID, {
        title: "Product Designer",
        department: "Design",
        location: "Pune",
        employment_type: "contract",
        posted_on: "2026-11-20",
        summary: "Shape how people find their way around the app.",
      }),
    ],
    ...overrides,
  };
}

export function careerJobDetailSource(overrides: Partial<CareerJobDetail> = {}): CareerJobDetail {
  return {
    ...careerJobSource(),
    company: "Azulejo Labs",
    sandbox: true,
    description_md: "Build the services behind payroll and hiring.\n\n### What you will do\n\n- Design small, clear APIs\n- Review code with care",
    ...overrides,
  };
}

/** A resume of `size` bytes: what the file picker hands the form. */
export function resumeFile(name = "resume.pdf", size = 2_048, type = "application/pdf"): File {
  return new File([new Uint8Array(size)], name, { type });
}

/** A form filled in as a careful applicant would, with a made-up name and address. */
export function filledApplication(overrides: Partial<ApplyValues> = {}): ApplyValues {
  return {
    first_name: "Tara",
    last_name: "Fernandes",
    email: "tara.fernandes@example.com",
    location: "Goa",
    cover_note: "",
    resume: resumeFile(),
    consent: true,
    website: "",
    ...overrides,
  };
}
