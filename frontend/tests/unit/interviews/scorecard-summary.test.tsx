import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ScorecardSummary } from "@/components/recruiting/scorecards/scorecard-summary";

import { aggregate, scorecard, scorecardSummary } from "../../support/interviews";

describe("the panel's scorecards", () => {
  it("shows the means per competency, how the recommendations fell, and every scorecard", () => {
    render(<ScorecardSummary summary={scorecardSummary()} />);
    const ratings = screen.getByRole("region", { name: "The panel's ratings" });
    expect(ratings.textContent).toContain("Means of 2 scorecards, out of 4");
    const means = within(ratings)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(means).toEqual(["Role skills3.5", "Problem solving3.0", "Communication3.5", "Collaboration3.0", "Ownership2.5"]);
    const bars = ratings.querySelectorAll<HTMLElement>(".grow-bar");
    expect([...bars].map((bar) => bar.style.width)).toEqual(["87.5%", "75%", "87.5%", "75%", "62.5%"]);
    expect(within(ratings).getByTestId("recommendation-summary").textContent).toBe("1 strong yes and 1 yes");

    const cards = within(screen.getByRole("list", { name: "Scorecards" })).getAllByTestId("scorecard");
    expect(cards).toHaveLength(2);
    expect(cards[0]!.textContent).toContain("Priya Nair");
    expect(cards[0]!.textContent).toContain("Strong yes");
    expect(within(cards[0]!).getAllByRole("definition").map((value) => value.textContent)).toEqual(["4", "3", "4", "3", "2"]);
    expect(cards[0]!.textContent).toContain("Talked through the cache's trade-offs clearly");
    expect(screen.queryByTestId("scorecards-hidden")).toBeNull();
  });

  it("keeps the rest hidden while the viewer's own scorecard is still to write", () => {
    render(
      <ScorecardSummary
        summary={scorecardSummary({ scorecards: [], aggregate: null, hiddenUntilSubmitted: true, awaiting: ["Priya Nair", "Arjun Mehta"] })}
      />,
    );
    expect(screen.getByTestId("scorecards-hidden").textContent).toBe("Submit yours to see the panel's scorecards. Until then nobody's ratings can sway yours.");
    expect(screen.queryByRole("region", { name: "The panel's ratings" })).toBeNull();
    expect(screen.queryByText("No scorecards yet.")).toBeNull();
    screen.getByText("Waiting for Priya Nair and Arjun Mehta.");
  });

  it("shows the viewer's own scorecard while the others stay hidden", () => {
    render(
      <ScorecardSummary
        summary={scorecardSummary({ scorecards: [scorecard("sc-own", "Kabir Shah")], aggregate: null, hiddenUntilSubmitted: true, awaiting: ["Priya Nair"] })}
      />,
    );
    screen.getByTestId("scorecards-hidden");
    expect(screen.getAllByTestId("scorecard").map((card) => card.textContent)).toEqual([expect.stringContaining("Kabir Shah")]);
  });

  it("says when nobody has written one yet", () => {
    render(
      <ScorecardSummary
        summary={scorecardSummary({ scorecards: [], aggregate: aggregate({ count: 0 }), hiddenUntilSubmitted: false, awaiting: ["Priya Nair"] })}
      />,
    );
    screen.getByText("No scorecards yet.");
    expect(screen.queryByRole("region", { name: "The panel's ratings" })).toBeNull();
    screen.getByText("Waiting for Priya Nair.");
  });
});
