import { describe, expect, it } from "vitest";

import { dayHeading, groupInterviews, interviewBadge, scorecardsIn, type InterviewDay } from "@/lib/recruiting/interviews";

import { NOW, TODAY, interview, ist, seat } from "../../support/interviews";

/** The ids of each day's interviews, in order. */
function ids(days: InterviewDay[]): [string, string[]][] {
  return days.map((day) => [day.date, day.interviews.map((item) => item.id)]);
}

/** An interview from `start` to `end` on `date`, company time. */
function at(id: string, date: string, start: string, end: string, candidateName = "Devika Rao") {
  return interview(id, { startsAt: ist(date, start), endsAt: ist(date, end), candidateName });
}

describe("interviews by day", () => {
  // NOW is 10:00 on Thursday 10 December in the offices.
  const interviews = [
    at("monday-late", "2026-12-14", "10:30", "11:30", "Devika Rao"),
    at("past-wednesday", "2026-12-09", "11:00", "12:00"),
    at("monday-early", "2026-12-14", "09:00", "10:00"),
    at("friday", "2026-12-11", "15:00", "16:00"),
    at("under-way", TODAY, "09:30", "10:30"),
    at("monday-late-too", "2026-12-14", "10:30", "11:15", "Aarav Kulkarni"),
    at("this-morning", TODAY, "08:00", "09:00"),
    at("just-ended", TODAY, "09:00", "10:00"),
  ];

  it("puts what is still to come soonest first, the one under way included", () => {
    expect(ids(groupInterviews(interviews, NOW).upcoming)).toEqual([
      [TODAY, ["under-way"]],
      ["2026-12-11", ["friday"]],
      ["2026-12-14", ["monday-early", "monday-late-too", "monday-late"]],
    ]);
  });

  it("puts what is over latest first", () => {
    expect(ids(groupInterviews(interviews, NOW).past)).toEqual([
      [TODAY, ["just-ended", "this-morning"]],
      ["2026-12-09", ["past-wednesday"]],
    ]);
  });

  it("groups by the offices' calendar, not UTC's", () => {
    // 00:15 on Tuesday 15 December in India is still Monday the 14th in UTC.
    const early = at("early", "2026-12-15", "00:15", "01:00");
    expect(early.startsAt).toBe("2026-12-14T18:45:00.000Z");
    expect(ids(groupInterviews([early], NOW).upcoming)).toEqual([["2026-12-15", ["early"]]]);
  });

  it("has nothing to group in an empty list", () => {
    expect(groupInterviews([], NOW)).toEqual({ upcoming: [], past: [] });
  });

  it("heads each day relative to today, with the year only when it differs", () => {
    expect(dayHeading(TODAY, TODAY)).toBe("Today, Thu 10 Dec");
    expect(dayHeading("2026-12-11", TODAY)).toBe("Tomorrow, Fri 11 Dec");
    expect(dayHeading("2026-12-09", TODAY)).toBe("Yesterday, Wed 9 Dec");
    expect(dayHeading("2026-12-14", TODAY)).toBe("Mon 14 Dec");
    expect(dayHeading("2027-01-04", TODAY)).toBe("Mon 4 Jan 2027");
  });
});

describe("where an interview stands for the viewer", () => {
  const mine = "open" as const;

  it("says nothing yet about one still to come", () => {
    expect(interviewBadge(interview("int-1"), NOW)).toBeNull();
    expect(interviewBadge(interview("int-1", { mySeat: mine }), NOW)).toBeNull();
  });

  it("shows one under way", () => {
    expect(interviewBadge(at("int-1", TODAY, "09:30", "10:30"), NOW)).toEqual({ label: "Under way", tone: "brand" });
    expect(interviewBadge({ ...at("int-1", TODAY, "09:30", "10:30"), mySeat: mine }, NOW)).toEqual({ label: "Under way", tone: "brand" });
  });

  it("asks for the viewer's scorecard once it is over, and thanks them once it is in", () => {
    const over = at("int-1", TODAY, "08:00", "09:00");
    expect(interviewBadge({ ...over, mySeat: mine }, NOW)).toEqual({ label: "Scorecard due", tone: "warning" });
    expect(interviewBadge({ ...over, mySeat: "submitted" }, NOW)).toEqual({ label: "Scorecard in", tone: "success" });
  });

  it("marks completed and cancelled interviews", () => {
    expect(interviewBadge({ ...at("int-1", TODAY, "08:00", "09:00"), status: "completed" }, NOW)).toEqual({ label: "Completed", tone: "success" });
    expect(interviewBadge({ ...at("int-1", TODAY, "08:00", "09:00"), status: "cancelled", mySeat: mine }, NOW)).toEqual({
      label: "Cancelled",
      tone: "neutral",
    });
    expect(interviewBadge(interview("int-1", { status: "cancelled" }), NOW)).toEqual({ label: "Cancelled", tone: "neutral" });
  });

  it("counts the panel's scorecards", () => {
    expect(scorecardsIn(interview("int-1", { panel: [seat("Priya Nair", ist(TODAY, "09:20")), seat("Arjun Mehta"), seat("Meera Iyer")] }))).toBe(
      "1 of 3 scorecards in",
    );
    expect(scorecardsIn(interview("int-1", { panel: [seat("Priya Nair")] }))).toBe("0 of 1 scorecard in");
  });
});
