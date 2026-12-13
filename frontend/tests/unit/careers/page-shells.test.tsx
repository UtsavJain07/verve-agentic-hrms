import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import CareerJobPage, { metadata as jobMetadata } from "@/app/(marketing)/careers/[id]/page";
import CareersPage, { metadata as listMetadata } from "@/app/(marketing)/careers/page";

// The streamed parts and the browser-loaded form stand in as markers: these tests are about the shell around them.
vi.mock("@/components/careers/careers-jobs", () => ({ CareersJobs: () => <div data-testid="streamed-jobs" /> }));
vi.mock("@/components/careers/career-job-details", () => ({ CareerJobDetails: () => <div data-testid="streamed-job" /> }));
vi.mock("@/components/careers/apply-form-loader", () => ({ ApplyFormLoader: () => <div data-testid="apply-form-loader" /> }));

describe("the careers pages' prerendered shells", () => {
  it("give the list page its heading and static metadata, with the jobs in the streamed part", () => {
    render(<CareersPage />);

    expect(screen.getByRole("heading", { level: 1, name: "Open jobs" })).toBeTruthy();
    expect(screen.getByTestId("streamed-jobs")).toBeTruthy();
    expect(listMetadata).toEqual({ title: "Careers", description: expect.any(String) });
  });

  it("put the job page's form beside the streamed job, never inside it, so the form can hide after an unavailable job", () => {
    render(<CareerJobPage params={Promise.resolve({ id: "0193a7c2-0000-7000-8000-00000000a001" })} />);

    expect(screen.getByRole("link", { name: "All open jobs" }).getAttribute("href")).toBe("/careers");
    const job = screen.getByTestId("streamed-job");
    const section = screen.getByTestId("apply-section");
    expect(screen.getByRole("heading", { level: 2, name: "Apply for this job" })).toBeTruthy();
    expect(section.contains(screen.getByTestId("apply-form-loader"))).toBe(true);
    // CSS hides the section after an unavailable job: they must be siblings, the job first.
    expect(job.parentElement).toBe(section.parentElement);
    expect(job.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(section.classList.contains("peer-data-unavailable:hidden")).toBe(true);
    expect(jobMetadata).toEqual({ title: "Open job", description: expect.any(String) });
  });
});
