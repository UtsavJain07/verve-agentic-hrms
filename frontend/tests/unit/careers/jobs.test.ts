import { describe, expect, it } from "vitest";

import { EMPLOYMENT_TYPE, openJobsCount, toCareerJobPageView, toCareersListView } from "@/lib/careers/jobs";

import { careerJobDetailSource, careerJobSource, careersPageSource, JOB_ID } from "../../support/careers";

describe("the careers views", () => {
  it("turns the listing into the company, the sandbox flag and the jobs in the API's order", () => {
    const view = toCareersListView(careersPageSource({ jobs: [careerJobSource(JOB_ID, { summary: "  Build the services.  " })] }));

    expect(view).toEqual({
      company: "Azulejo Labs",
      sandbox: true,
      jobs: [
        {
          id: JOB_ID,
          title: "Senior Backend Engineer",
          department: "Engineering",
          location: "Bengaluru HQ",
          employmentType: "full_time",
          postedOn: "2026-12-01",
          summary: "Build the services.",
        },
      ],
    });
  });

  it("keeps a job's description, and the company and sandbox flag its page shows", () => {
    const view = toCareerJobPageView(careerJobDetailSource({ sandbox: false, company: "Azulejo Labs" }));

    expect(view.sandbox).toBe(false);
    expect(view.company).toBe("Azulejo Labs");
    expect(view.job.title).toBe("Senior Backend Engineer");
    expect(view.job.descriptionMd).toContain("### What you will do");
  });

  it("names every kind of employment the way an applicant reads it", () => {
    expect(EMPLOYMENT_TYPE).toEqual({ full_time: "Full time", part_time: "Part time", contract: "Contract", intern: "Internship" });
  });

  it("counts open jobs in words", () => {
    expect(openJobsCount(0)).toBe("No open jobs");
    expect(openJobsCount(1)).toBe("1 open job");
    expect(openJobsCount(6)).toBe("6 open jobs");
  });
});
