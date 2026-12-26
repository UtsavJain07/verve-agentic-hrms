import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { JobTabs, jobTabHref } from "@/components/recruiting/job-tabs/job-tabs";

import { JOB_ID } from "./fixtures";

function tabs(): HTMLElement[] {
  return within(screen.getByRole("navigation", { name: "Job pages" })).getAllByRole("link");
}

describe("a job's tabs", () => {
  it("links each of the job's pages and marks the current one", () => {
    render(<JobTabs jobId={JOB_ID} current="rubric" canAudit />);
    expect(tabs().map((tab) => [tab.textContent, tab.getAttribute("href"), tab.getAttribute("aria-current")])).toEqual([
      ["Pipeline", `/app/recruiting/jobs/${JOB_ID}`, null],
      ["Screening", `/app/recruiting/jobs/${JOB_ID}/screening`, null],
      ["Rubric", `/app/recruiting/jobs/${JOB_ID}/rubric`, "page"],
      ["Fairness", `/app/recruiting/jobs/${JOB_ID}/fairness`, null],
    ]);
  });

  it("leaves out the fairness tab for viewers who cannot run audits, unless they are on it", () => {
    const { unmount } = render(<JobTabs jobId={JOB_ID} current="screening" canAudit={false} />);
    expect(tabs().map((tab) => tab.textContent)).toEqual(["Pipeline", "Screening", "Rubric"]);
    unmount();
    render(<JobTabs jobId={JOB_ID} current="fairness" canAudit={false} />);
    expect(tabs().map((tab) => tab.textContent)).toEqual(["Pipeline", "Screening", "Rubric", "Fairness"]);
  });

  it("escapes the job's id in its links", () => {
    expect(jobTabHref("a/b", "screening")).toBe("/app/recruiting/jobs/a%2Fb/screening");
  });
});
