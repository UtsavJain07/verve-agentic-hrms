import { describe, expect, it } from "vitest";

import { lockedPanel, toInterviewView } from "@/lib/recruiting/interviews";
import { toScorecardSummaryView, toScorecardView } from "@/lib/recruiting/scorecards";

import { interviewSource, ist, panelist, ratings, scorecardSource, scorecardSummarySource } from "../../support/interviews";

/** Someone as a panel seat or a scorecard names them: no tile colour, no department. */
function named(name: string, title: string | null) {
  return { id: panelist(name).id, name, tileColor: "", title, department: null };
}

describe("interviews from the API", () => {
  it("become the view the pages use", () => {
    expect(toInterviewView(interviewSource("int-1"))).toEqual({
      id: "int-1",
      applicationId: "app-devika",
      requisitionId: "req-backend",
      candidateId: "cand-devika",
      candidateName: "Devika Rao",
      jobTitle: "Backend Engineer",
      kind: "technical",
      startsAt: "2026-12-14T05:00:00.000Z",
      endsAt: "2026-12-14T06:00:00.000Z",
      mode: "video",
      locationId: null,
      location: null,
      meetingLink: "https://meet.example.com/int-1",
      status: "scheduled",
      cancelReason: null,
      panel: [
        { person: named("Priya Nair", "Software Engineer"), submittedAt: null },
        { person: named("Arjun Mehta", "Software Engineer"), submittedAt: null },
      ],
      mySeat: null,
      scheduledBy: "Meera Iyer",
      version: 1,
    });
  });

  it("keep the office of an interview there, the viewer's seat and the scorecards that are in", () => {
    const view = toInterviewView(
      interviewSource("int-2", {
        mode: "onsite",
        location: { id: "loc-pune", name: "Pune", city: "Pune" },
        meeting_link: null,
        my_seat: "open",
        panel: [
          { employee_id: panelist("Priya Nair").id, name: "Priya Nair", title: "Software Engineer", submitted_at: ist("2026-12-14", "12:00") },
          { employee_id: panelist("Kabir Shah").id, name: "Kabir Shah", title: "Engineering Manager", submitted_at: null },
        ],
      }),
    );
    expect(view).toMatchObject({ mode: "onsite", locationId: "loc-pune", location: "Pune", meetingLink: null, mySeat: "open" });
    expect(view.panel.map((seat) => seat.submittedAt)).toEqual(["2026-12-14T06:30:00.000Z", null]);
    expect(lockedPanel(view)).toEqual([panelist("Priya Nair").id]);
  });
});

describe("scorecards from the API", () => {
  it("become the view the pages use, the means read as numbers", () => {
    const view = toScorecardSummaryView(scorecardSummarySource());
    expect(view.aggregate).toEqual({
      count: 2,
      means: { role_skills: 3.5, problem_solving: 3, communication: 3.5, collaboration: 3, ownership: 2.5 },
      recommendations: { strong_no: 0, no: 0, yes: 1, strong_yes: 1 },
    });
    expect(view.hiddenUntilSubmitted).toBe(false);
    expect(view.awaiting).toEqual([]);
    expect(view.scorecards[0]).toEqual({
      id: "sc-priya",
      interviewer: named("Priya Nair", null),
      interviewKind: "technical",
      ratings: ratings({ role_skills: 4, communication: 4, ownership: 2 }),
      recommendation: "strong_yes",
      notes: "Talked through the cache's trade-offs clearly and asked good questions about the data.",
      submittedAt: "2026-12-14T06:40:00.000Z",
    });
  });

  it("keep the aggregate out while the viewer's own scorecard is still to write", () => {
    const view = toScorecardSummaryView(scorecardSummarySource({ scorecards: [], aggregate: null, hidden_until_submitted: true, awaiting: ["Priya Nair"] }));
    expect(view).toEqual({ scorecards: [], aggregate: null, hiddenUntilSubmitted: true, awaiting: ["Priya Nair"] });
  });

  it("count a recommendation nobody made as none, and a mean that is not a number as zero", () => {
    const view = toScorecardSummaryView(
      scorecardSummarySource({ aggregate: { count: 1, means: { role_skills: "4.0", ownership: "n/a" }, recommendations: { no: 1 } } }),
    );
    expect(view.aggregate?.means).toEqual({ role_skills: 4, problem_solving: 0, communication: 0, collaboration: 0, ownership: 0 });
    expect(view.aggregate?.recommendations).toEqual({ strong_no: 0, no: 1, yes: 0, strong_yes: 0 });
  });

  it("read each rating as one of the four points", () => {
    const view = toScorecardView(
      scorecardSource("sc-1", "Arjun Mehta", { ratings: { role_skills: 5, problem_solving: 0, communication: 2.6, collaboration: 1, ownership: 4 } }),
    );
    expect(view.ratings).toEqual({ role_skills: 4, problem_solving: 1, communication: 3, collaboration: 1, ownership: 4 });
  });
});
