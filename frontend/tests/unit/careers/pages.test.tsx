import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CareerJobDetails } from "@/components/careers/career-job-details";
import { CareersJobs } from "@/components/careers/careers-jobs";
import { SANDBOX_NOTICE } from "@/components/careers/sandbox-notice";

import { careerJobDetailSource, careersPageSource, DESIGN_JOB_ID, JOB_ID } from "../../support/careers";

const network = vi.hoisted(() => ({ fetch: (() => Promise.resolve(new Response(null, { status: 501 }))) as (request: Request) => Promise<Response> }));

// The public client, sending to a fake API: the pages' own requests are what the tests look at.
vi.mock("@/lib/server/public-api", async () => {
  const { default: createClient } = await import("openapi-fetch");
  return { publicApi: async () => createClient({ baseUrl: "http://api.test/api/v1", fetch: (request: Request) => network.fetch(request) }) };
});

let requests: string[];

/** Answers `path` with `response()` and anything else with a 404 problem, keeping every path asked for. */
function answer(path: string, response: () => Response) {
  network.fetch = async (request) => {
    const asked = new URL(request.url).pathname;
    requests.push(asked);
    return asked === path
      ? response()
      : new Response(JSON.stringify({ type: "urn:verve:problem:not-found", title: "Not found", status: 404 }), {
          status: 404,
          headers: { "content-type": "application/problem+json" },
        });
  };
}

beforeEach(() => {
  requests = [];
  network.fetch = () => Promise.reject(new TypeError("fetch failed"));
});

describe("the careers list, streamed from the server", () => {
  it("shows the sandbox notice, the company and each open job as a card linking to its page", async () => {
    answer("/api/v1/careers/jobs", () => Response.json(careersPageSource()));
    render(await CareersJobs());

    expect(requests).toEqual(["/api/v1/careers/jobs"]);
    expect(screen.getByTestId("sandbox-notice").textContent).toBe(SANDBOX_NOTICE);
    expect(screen.getByText("Azulejo Labs").parentElement?.textContent).toBe("Azulejo Labs · 2 open jobs");
    const cards = screen.getAllByTestId("job-card");
    expect(cards).toHaveLength(2);
    const first = within(cards[0]!);
    expect(first.getByRole("link", { name: "Senior Backend Engineer" }).getAttribute("href")).toBe(`/careers/${JOB_ID}`);
    expect(first.getByText("Engineering")).toBeTruthy();
    expect(first.getByText("Bengaluru HQ")).toBeTruthy();
    expect(first.getByText("Full time")).toBeTruthy();
    expect(first.getByText("1 Dec 2026").getAttribute("datetime")).toBe("2026-12-01");
    expect(within(cards[1]!).getByRole("link", { name: "Product Designer" }).getAttribute("href")).toBe(`/careers/${DESIGN_JOB_ID}`);
    expect(within(cards[1]!).getByText("Contract")).toBeTruthy();
  });

  it("leaves the notice out on a real deployment, and says so when nothing is open", async () => {
    answer("/api/v1/careers/jobs", () => Response.json(careersPageSource({ sandbox: false, jobs: [] })));
    render(await CareersJobs());

    expect(screen.queryByTestId("sandbox-notice")).toBeNull();
    expect(screen.getByText("No jobs are open right now. New ones appear here as soon as they open.")).toBeTruthy();
  });

  it("offers to try again when the API cannot be reached", async () => {
    render(await CareersJobs());

    expect(screen.getByRole("heading", { level: 2, name: "Open jobs cannot be shown right now" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Try again" }).getAttribute("href")).toBe("/careers");
    expect(screen.queryByTestId("job-card")).toBeNull();
  });
});

describe("a job's page, streamed from the server", () => {
  it("shows the job with its facts, the sandbox notice and the description rendered from Markdown", async () => {
    answer(`/api/v1/careers/jobs/${JOB_ID}`, () => Response.json(careerJobDetailSource()));
    render(await CareerJobDetails({ params: Promise.resolve({ id: JOB_ID }) }));

    const job = screen.getByTestId("career-job");
    expect(within(job).getByRole("heading", { level: 1, name: "Senior Backend Engineer" })).toBeTruthy();
    expect(within(job).getByText("Azulejo Labs")).toBeTruthy();
    expect(within(job).getByTestId("sandbox-notice")).toBeTruthy();
    expect(within(job).getByRole("heading", { level: 2, name: "About the job" })).toBeTruthy();
    expect(within(job).getByRole("heading", { level: 3, name: "What you will do" })).toBeTruthy();
    expect(within(job).getByText("Review code with care")).toBeTruthy();
    // An open job leaves the application section alone.
    expect(document.querySelector("[data-unavailable]")).toBeNull();
  });

  it("marks a job that is not open as unavailable, so the application section hides", async () => {
    answer("/api/v1/careers/jobs", () => Response.json(careersPageSource()));
    render(await CareerJobDetails({ params: Promise.resolve({ id: JOB_ID }) }));

    const heading = screen.getByRole("heading", { level: 1, name: "This job is not open" });
    const marker = heading.closest("[data-unavailable]");
    expect(marker?.classList.contains("peer")).toBe(true);
    expect(screen.queryByRole("link", { name: "Try again" })).toBeNull();
    expect(screen.getByRole("link", { name: "See all open jobs" }).getAttribute("href")).toBe("/careers");
  });

  it("never asks the API about an id that cannot be a job", async () => {
    answer(`/api/v1/careers/jobs/${JOB_ID}`, () => Response.json(careerJobDetailSource()));
    render(await CareerJobDetails({ params: Promise.resolve({ id: "../admin" }) }));

    expect(requests).toEqual([]);
    expect(screen.getByRole("heading", { level: 1, name: "This job is not open" })).toBeTruthy();
  });

  it("offers to try the same job again when the API fails", async () => {
    render(await CareerJobDetails({ params: Promise.resolve({ id: JOB_ID }) }));

    expect(screen.getByRole("heading", { level: 1, name: "This job cannot be shown right now" }).closest("[data-unavailable]")).not.toBeNull();
    expect(screen.getByRole("link", { name: "Try again" }).getAttribute("href")).toBe(`/careers/${JOB_ID}`);
  });
});
