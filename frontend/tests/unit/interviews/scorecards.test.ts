import { describe, expect, it } from "vitest";

import {
  COMPETENCIES,
  NOTES_MAX,
  awaitingText,
  competencyLabel,
  emptyScorecard,
  firstScorecardProblem,
  formatMean,
  meanShare,
  recommendationLabel,
  recommendationSummary,
  recommendationTone,
  scorecardBody,
  scorecardProblems,
  type ScorecardDraft,
} from "@/lib/recruiting/scorecards";

import { ratings, recommendations } from "../../support/interviews";

function draft(overrides: Partial<ScorecardDraft> = {}): ScorecardDraft {
  return { ratings: ratings(), recommendation: "yes", notes: "Explained the trade-offs clearly.", ...overrides };
}

describe("a scorecard being written", () => {
  it("rates the five competencies the API keeps, in the form's order", () => {
    expect(COMPETENCIES.map(({ key }) => key)).toEqual(["role_skills", "problem_solving", "communication", "collaboration", "ownership"]);
    expect(competencyLabel("problem_solving")).toBe("Problem solving");
  });

  it("asks for every rating, the recommendation and notes", () => {
    expect(scorecardProblems(emptyScorecard())).toEqual({
      role_skills: "Rate role skills from 1 to 4.",
      problem_solving: "Rate problem solving from 1 to 4.",
      communication: "Rate communication from 1 to 4.",
      collaboration: "Rate collaboration from 1 to 4.",
      ownership: "Rate ownership from 1 to 4.",
      recommendation: "Choose your recommendation.",
      notes: "Write what you saw, so the ratings have their reasons.",
    });
    expect(scorecardProblems(draft())).toEqual({});
  });

  it("wants notes with words in them, up to 4,000 characters", () => {
    expect(scorecardProblems(draft({ notes: "  \n " })).notes).toBe("Write what you saw, so the ratings have their reasons.");
    expect(scorecardProblems(draft({ notes: "x".repeat(NOTES_MAX) }))).toEqual({});
    expect(scorecardProblems(draft({ notes: ` ${"x".repeat(NOTES_MAX)}  ` }))).toEqual({});
    expect(scorecardProblems(draft({ notes: "x".repeat(NOTES_MAX + 1) })).notes).toBe("Keep the notes to 4,000 characters or fewer.");
  });

  it("names the first thing left out in the order the form shows it", () => {
    expect(firstScorecardProblem(scorecardProblems(emptyScorecard()))).toBe("role_skills");
    expect(firstScorecardProblem(scorecardProblems(draft({ ratings: { ...ratings(), ownership: undefined }, notes: "" })))).toBe("ownership");
    expect(firstScorecardProblem(scorecardProblems(draft({ recommendation: null, notes: "" })))).toBe("recommendation");
    expect(firstScorecardProblem(scorecardProblems(draft({ notes: "" })))).toBe("notes");
    expect(firstScorecardProblem({})).toBeNull();
  });

  it("sends all five ratings, the recommendation and the notes trimmed", () => {
    expect(
      scorecardBody(draft({ ratings: ratings({ role_skills: 4, ownership: 2 }), recommendation: "strong_yes", notes: "  Careful with edge cases.\n" })),
    ).toEqual({
      ratings: { role_skills: 4, problem_solving: 3, communication: 3, collaboration: 3, ownership: 2 },
      recommendation: "strong_yes",
      notes: "Careful with edge cases.",
    });
  });

  it("sends nothing while anything is missing", () => {
    expect(scorecardBody(emptyScorecard())).toBeNull();
    expect(scorecardBody(draft({ ratings: { ...ratings(), communication: undefined } }))).toBeNull();
    expect(scorecardBody(draft({ recommendation: null }))).toBeNull();
    expect(scorecardBody(draft({ notes: " " }))).toBeNull();
  });
});

describe("the panel's scorecards", () => {
  it("names and colours the recommendations", () => {
    expect(recommendationLabel("strong_no")).toBe("Strong no");
    expect(recommendationLabel("yes")).toBe("Yes");
    expect(recommendationTone("strong_no")).toBe("danger");
    expect(recommendationTone("no")).toBe("warning");
    expect(recommendationTone("strong_yes")).toBe("success");
  });

  it("writes means to one decimal and sizes their bars on the 4-point scale", () => {
    expect(formatMean(3)).toBe("3.0");
    expect(formatMean(2.5)).toBe("2.5");
    expect(meanShare(4)).toBe(100);
    expect(meanShare(2)).toBe(50);
    expect(meanShare(5)).toBe(100);
    expect(meanShare(-1)).toBe(0);
  });

  it("sums up how the recommendations fell, strongest for first", () => {
    expect(recommendationSummary(recommendations())).toBe("No recommendations yet.");
    expect(recommendationSummary(recommendations({ yes: 1 }))).toBe("1 yes");
    expect(recommendationSummary(recommendations({ strong_yes: 2, yes: 1, no: 1 }))).toBe("2 strong yes, 1 yes and 1 no");
    expect(recommendationSummary(recommendations({ strong_no: 1, strong_yes: 1 }))).toBe("1 strong yes and 1 strong no");
  });

  it("names who is still writing", () => {
    expect(awaitingText([])).toBe("");
    expect(awaitingText(["Arjun Mehta"])).toBe("Waiting for Arjun Mehta.");
    expect(awaitingText(["Arjun Mehta", "Meera Iyer", "Kabir Shah"])).toBe("Waiting for Arjun Mehta, Meera Iyer and Kabir Shah.");
  });
});
