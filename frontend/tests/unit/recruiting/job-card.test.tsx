import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FunnelSparkline } from "@/components/recruiting/jobs/funnel-sparkline";
import { JobCard } from "@/components/recruiting/jobs/job-card";
import { JobFilters, NO_JOB_FILTERS } from "@/components/recruiting/jobs/job-filters";
import { toJobSummary } from "@/lib/recruiting/mappers";

import { TODAY, jobSource } from "../../support/recruiting";

const NOBODY = { applied: 0, screening: 0, interview: 0, offer: 0, hired: 0, rejected: 0, withdrawn: 0 };

describe("a job's card", () => {
  it("shows an open job: its title goes to the pipeline, and Details opens its drawer", () => {
    const job = toJobSummary(jobSource("req-backend", { hired_count: 1 }));
    const onOpen = vi.fn();
    render(<JobCard job={job} day={TODAY} onOpen={onOpen} />);

    const card = screen.getByRole("article", { name: "Senior Backend Engineer" });
    const title = within(card).getByRole("heading", { level: 2 });
    expect(within(title).getByRole("link", { name: "Senior Backend Engineer" }).getAttribute("href")).toBe("/app/recruiting/jobs/req-backend");
    expect(within(card).getByText("Engineering · Bengaluru office")).toBeTruthy();
    expect(within(card).getByTestId("requisition-status").textContent).toBe("Open");
    expect(within(card).getByText("Arjun Mehta").parentElement?.textContent).toBe("Arjun Mehta, hiring manager");
    expect(within(card).getByText("1 of 2 hired")).toBeTruthy();
    expect(within(card).getByText("Open 20 days")).toBeTruthy();
    expect(within(card).getByRole("img", { name: "Candidates by stage: 4 applied, 2 in screening, 1 interviewing, 1 with an offer, none hired." })).toBeTruthy();
    expect(within(card).getByText("8 candidates")).toBeTruthy();

    fireEvent.click(within(card).getByRole("button", { name: "Details of Senior Backend Engineer" }));
    expect(onOpen).toHaveBeenCalledWith(job);
  });

  it("opens a draft from its title, since it has no pipeline yet", () => {
    const job = toJobSummary(jobSource("req-draft", { status: "draft", opened_at: null, stage_counts: NOBODY }));
    const onOpen = vi.fn();
    render(<JobCard job={job} day={TODAY} onOpen={onOpen} />);

    const card = screen.getByRole("article", { name: "Senior Backend Engineer" });
    expect(within(card).queryByRole("link")).toBeNull();
    expect(within(card).queryByRole("button", { name: /^Details/ })).toBeNull();
    expect(within(card).getByTestId("requisition-status").textContent).toBe("Draft");
    expect(within(card).getByText("Not open yet")).toBeTruthy();
    expect(within(card).getByRole("img", { name: "No candidates yet." })).toBeTruthy();
    expect(within(card).getByText("No candidates yet")).toBeTruthy();

    fireEvent.click(within(card).getByRole("button", { name: "Senior Backend Engineer" }));
    expect(onOpen).toHaveBeenCalledWith(job);
  });

  it("says how long a closed job was open and still goes to its pipeline", () => {
    const job = toJobSummary(jobSource("req-closed", { status: "closed", hired_count: 2 }));
    render(<JobCard job={job} day={TODAY} onOpen={vi.fn()} />);

    expect(screen.getByTestId("requisition-status").textContent).toBe("Closed");
    expect(screen.getByText("Opened 20 Nov 2026")).toBeTruthy();
    expect(screen.getByText("2 of 2 hired")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Senior Backend Engineer" })).toBeTruthy();
  });
});

describe("the funnel sparkline", () => {
  it("draws a bar per stage, Applied to Hired, with a tooltip each, and empty stages as grey stubs", () => {
    render(<FunnelSparkline counts={{ applied: 6, screening: 3, interview: 0, offer: 1, hired: 1 }} />);

    const svg = screen.getByRole("img", { name: "Candidates by stage: 6 applied, 3 in screening, none interviewing, 1 with an offer, 1 hired." });
    const bars = Array.from(svg.querySelectorAll("g"));
    expect(bars.map((bar) => bar.dataset.stage)).toEqual(["applied", "screening", "interview", "offer", "hired"]);
    expect(bars.map((bar) => bar.querySelector("title")?.textContent)).toEqual(["Applied: 6", "Screening: 3", "Interview: 0", "Offer: 1", "Hired: 1"]);
    expect(bars.map((bar) => bar.querySelector("path")?.getAttribute("class"))).toEqual(["fill-terracotta", "fill-terracotta", "fill-grout-strong", "fill-terracotta", "fill-terracotta"]);
  });
});

describe("the job filters", () => {
  it("filters by status, in the order a job moves through them", () => {
    const onChange = vi.fn();
    render(<JobFilters value={NO_JOB_FILTERS} onChange={onChange} />);

    const status = screen.getByRole("combobox", { name: "Status" });
    expect(within(status).getAllByRole("option").map((option) => option.textContent)).toEqual(["Every status", "Draft", "Waiting for approval", "Open", "On hold", "Closed"]);
    expect(screen.queryByRole("combobox", { name: "Department" })).toBeNull();

    fireEvent.change(status, { target: { value: "on_hold" } });
    expect(onChange).toHaveBeenCalledWith({ status: "on_hold", departmentId: "" });
  });

  it("filters by department, A to Z, when there are departments to choose from", () => {
    const onChange = vi.fn();
    const departments = [
      { id: "dept-sales", name: "Sales" },
      { id: "dept-engineering", name: "Engineering" },
      { id: "dept-finance", name: "Finance" },
    ];
    render(<JobFilters value={{ status: "open", departmentId: "" }} onChange={onChange} departments={departments} />);

    const department = screen.getByRole("combobox", { name: "Department" });
    expect(within(department).getAllByRole("option").map((option) => option.textContent)).toEqual(["Every department", "Engineering", "Finance", "Sales"]);

    fireEvent.change(department, { target: { value: "dept-finance" } });
    expect(onChange).toHaveBeenCalledWith({ status: "open", departmentId: "dept-finance" });
  });
});
