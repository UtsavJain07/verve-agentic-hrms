import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { InterviewList } from "@/components/recruiting/interviews/interview-list";

import { NOW, TODAY, interview, ist, seat } from "../../support/interviews";

const INTERVIEWS = [
  interview("int-monday", { panel: [seat("Priya Nair", ist("2026-12-14", "12:00")), seat("Arjun Mehta")] }),
  interview("int-friday", {
    candidateName: "Aarav Kulkarni",
    jobTitle: "Product Designer",
    kind: "case_study",
    startsAt: ist("2026-12-11", "15:00"),
    endsAt: ist("2026-12-11", "16:30"),
    mode: "onsite",
    locationId: "loc-pune",
    location: "Pune",
  }),
  interview("int-done", {
    candidateName: "Lena Fischer",
    kind: "screening_call",
    startsAt: ist(TODAY, "08:00"),
    endsAt: ist(TODAY, "08:30"),
    mySeat: "open",
  }),
  interview("int-cancelled", {
    candidateName: "Sam Okafor",
    startsAt: ist("2026-12-09", "11:00"),
    endsAt: ist("2026-12-09", "12:00"),
    status: "cancelled",
    cancelReason: "The candidate asked to move it.",
  }),
];

function rows(section: HTMLElement): string[] {
  return within(section)
    .queryAllByTestId("interview-row")
    .map((row) => row.dataset.interviewId ?? "");
}

describe("the interview list", () => {
  it("lists what is coming up and what is past, each by day under its own heading", () => {
    render(<InterviewList interviews={INTERVIEWS} now={NOW} today={TODAY} />);
    const coming = screen.getByRole("region", { name: "Coming up" });
    const past = screen.getByRole("region", { name: "Past" });
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual(["Coming up", "Past"]);

    expect(rows(coming)).toEqual(["int-friday", "int-monday"]);
    expect(within(coming).getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Tomorrow, Fri 11 Dec", "Mon 14 Dec"]);
    expect(rows(past)).toEqual(["int-done", "int-cancelled"]);
    expect(within(past).getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent)).toEqual(["Today, Thu 10 Dec", "Yesterday, Wed 9 Dec"]);
  });

  it("gives each interview its time with the zone, what it is and where, linked to its page", () => {
    render(<InterviewList interviews={INTERVIEWS} now={NOW} today={TODAY} />);
    const friday = screen.getAllByTestId("interview-row").find((row) => row.dataset.interviewId === "int-friday")!;
    const link = within(friday).getByRole("link");
    expect(link.getAttribute("href")).toBe("/app/recruiting/interviews/int-friday");

    const time = friday.querySelector("time")!;
    expect(time.textContent).toBe("15:00–16:30");
    expect(time.getAttribute("datetime")).toBe("2026-12-11T09:30:00.000Z");
    const zone = friday.querySelector("abbr")!;
    expect(zone.textContent).toBe("IST");
    expect(zone.getAttribute("title")).toBe("India Standard Time");

    expect(friday.textContent).toContain("Aarav Kulkarni");
    expect(friday.textContent).toContain("Case study for Product Designer");
    expect(friday.textContent).toContain("Pune");
    expect(screen.getAllByTestId("interview-row").find((row) => row.dataset.interviewId === "int-monday")!.textContent).toContain("Video call");
  });

  it("says where each one stands for the viewer", () => {
    render(<InterviewList interviews={INTERVIEWS} now={NOW} today={TODAY} />);
    const row = (id: string) => screen.getAllByTestId("interview-row").find((item) => item.dataset.interviewId === id)!;
    expect(row("int-done").textContent).toContain("Scorecard due");
    expect(row("int-cancelled").textContent).toContain("Cancelled");
    expect(row("int-cancelled").querySelector(".line-through")?.textContent).toBe("Sam Okafor");
    expect(row("int-friday").textContent).not.toMatch(/Scorecard|Cancelled|Under way/);
  });

  it("shows each panel's progress when asked, except on a cancelled interview", () => {
    render(<InterviewList interviews={INTERVIEWS} now={NOW} today={TODAY} showProgress />);
    const row = (id: string) => screen.getAllByTestId("interview-row").find((item) => item.dataset.interviewId === id)!;
    expect(row("int-monday").textContent).toContain("1 of 2 scorecards in");
    expect(row("int-cancelled").textContent).not.toContain("scorecards in");
  });

  it("keeps the progress out by default", () => {
    render(<InterviewList interviews={INTERVIEWS} now={NOW} today={TODAY} />);
    expect(screen.queryByText("1 of 2 scorecards in")).toBeNull();
  });

  it("says so when a section is empty", () => {
    render(<InterviewList interviews={[]} now={NOW} today={TODAY} />);
    screen.getByText("No interviews coming up.");
    screen.getByText("No past interviews.");
    expect(screen.queryAllByTestId("interview-day")).toHaveLength(0);
  });
});
